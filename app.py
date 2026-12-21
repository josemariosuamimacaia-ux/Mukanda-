import os, re, hmac, secrets, hashlib
from datetime import datetime, date
from urllib.parse import urlparse, urlencode, urlunparse, parse_qsl
from functools import wraps

from flask import Flask, render_template, request, redirect, url_for, session, flash, abort, Response
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect, CSRFError
from jinja2 import DictLoader
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import func, text as sql_text

# Páginas e estilo ficam dentro deste ficheiro: não são precisas pastas no GitHub.
TEMPLATES = {
    'base.html': r"""<!doctype html>
<html lang="pt">
<head>
  <meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#151515">
  <title>{% block title %}Mukanda · Parceiros{% endblock %}</title>
  <link rel="stylesheet" href="{{ url_for('static', filename='style.css') }}">
</head>
<body>
  <header class="topbar">
    <a class="brand" href="{{ url_for('home') }}"><span class="brand-mark">M</span><span>MUKANDA</span></a>
    <nav>
      {% if current_partner %}<a href="{{ url_for('dashboard') }}">Meu painel</a><a href="{{ url_for('logout') }}">Sair</a>
      {% elif session.get('owner_ok') %}<a href="{{ url_for('owner_dashboard') }}">Administração</a><a href="{{ url_for('owner_logout') }}">Sair</a>
      {% else %}<a href="{{ url_for('login') }}">Entrar</a><a class="nav-cta" href="{{ url_for('register') }}">Criar conta</a>{% endif %}
    </nav>
    <a class="maintenance" href="{{ url_for('owner_login') }}" title="Área reservada de manutenção">Manutenção</a>
  </header>
  <main class="container">
    {% with messages = get_flashed_messages(with_categories=true) %}{% if messages %}<div class="messages">{% for category, message in messages %}<div class="alert {{ category }}">{{ message }}</div>{% endfor %}</div>{% endif %}{% endwith %}
    {% block content %}{% endblock %}
  </main>
  <footer>© {{ year }} Mukanda · Portal de parceiros</footer>
</body></html>
""",
    'dashboard.html': r"""{% extends 'base.html' %}{% block title %}Meu painel · Mukanda{% endblock %}{% block content %}
<div class="page-head"><div><div class="eyebrow">PAINEL DO PARCEIRO</div><h1>Olá, {{ p.name }}.</h1><p class="muted">{{ p.company or 'Parceiro Mukanda' }} · Conta ativa</p></div><span class="status-pill">Aprovada</span></div>
<section class="stats-grid"><article class="stat"><span>Cliques no link</span><strong>{{ stats.clicks }}</strong><small>Acessos registados pelo portal</small></article><article class="stat"><span>Clientes confirmados</span><strong>{{ stats.clients }}</strong><small>{{ stats.month_clients }} neste mês</small></article><article class="stat"><span>Comissões acumuladas</span><strong>{{ '{:,.0f}'.format(stats.earned).replace(',', ' ') }} <small>Kz</small></strong><small>15% dos valores confirmados</small></article><article class="stat"><span>Já recebido</span><strong>{{ '{:,.0f}'.format(stats.paid).replace(',', ' ') }} <small>Kz</small></strong><small>Levantamentos pagos</small></article><article class="stat highlight"><span>Saldo disponível</span><strong>{{ '{:,.0f}'.format(stats.balance).replace(',', ' ') }} <small>Kz</small></strong><small>Após pedidos pendentes</small></article></section>
<section class="panel progress-panel"><div class="split"><div><div class="eyebrow">META DE LEVANTAMENTO</div><h2>{{ stats.clients }} <span>/ 20 clientes</span></h2></div><span class="progress-percent">{{ [100, (stats.clients * 5)]|min }}%</span></div><div class="progress"><span style="width:{{ [100, stats.clients * 5]|min }}%"></span></div><p class="muted">A meta é acumulada. Os clientes confirmados de meses anteriores continuam a contar.</p>
<form method="post" action="{{ url_for('request_payout') }}"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}"><button class="button primary" {% if not stats.can_withdraw %}disabled{% endif %}>Solicitar levantamento do saldo</button>{% if not stats.can_withdraw %}<small class="muted inline-note">Disponível ao atingir 20 clientes confirmados e saldo positivo.</small>{% endif %}</form></section>
<section class="panel link-panel"><div><div class="eyebrow">O TEU LINK DE PUBLICIDADE</div><h2>Partilha o teu link</h2><p class="muted">Os clientes que chegarem através deste endereço ficam associados à tua referência, desde que o Mukanda principal preserve o parâmetro de origem.</p></div><div class="copyline"><input readonly value="{{ referral_url }}" id="refLink"><button class="button dark" type="button" onclick="navigator.clipboard.writeText(document.getElementById('refLink').value).then(()=>this.textContent='Copiado!').catch(()=>document.getElementById('refLink').select())">Copiar link</button></div></section>
<section class="panel"><div class="section-head"><div><div class="eyebrow">ATIVIDADE</div><h2>Clientes confirmados</h2></div><span class="count">{{ clients|length }} registos recentes</span></div><div class="table-scroll"><table><thead><tr><th>Cliente</th><th>Referência</th><th>Data</th><th>Comissão</th></tr></thead><tbody>{% for c in clients %}<tr><td>{{ c.client_name }}</td><td>{{ c.reference }}</td><td>{{ c.confirmed_at.strftime('%d/%m/%Y') }}</td><td class="money">{{ '{:,.0f}'.format(c.commission).replace(',', ' ') }} Kz</td></tr>{% else %}<tr><td colspan="4" class="empty">Ainda não existem clientes confirmados na tua conta.</td></tr>{% endfor %}</tbody></table></div></section>
<section class="panel"><div class="section-head"><div><div class="eyebrow">LEVANTAMENTOS</div><h2>Histórico de pedidos</h2></div></div><div class="table-scroll"><table><thead><tr><th>Pedido</th><th>Estado</th><th>Valor</th></tr></thead><tbody>{% for x in payouts %}<tr><td>{{ x.requested_at.strftime('%d/%m/%Y') }}</td><td><span class="tag {{ x.status }}">{{ {'requested':'Em análise','paid':'Pago','rejected':'Rejeitado'}.get(x.status,x.status) }}</span></td><td class="money">{{ '{:,.0f}'.format(x.amount).replace(',', ' ') }} Kz</td></tr>{% else %}<tr><td colspan="3" class="empty">Ainda não fizeste pedidos de levantamento.</td></tr>{% endfor %}</tbody></table></div></section>
{% endblock %}
""",
    'error.html': r"""{% extends 'base.html' %}{% block content %}<section class="form-wrap"><div class="eyebrow">ERRO 404</div><h1>Não encontrámos esta página.</h1><p class="muted">{{ message }}</p><a class="button primary" href="{{ url_for('home') }}">Voltar ao início</a></section>{% endblock %}
""",
    'home.html': r"""{% extends 'base.html' %}{% block title %}Mukanda · Portal de parceiros{% endblock %}{% block content %}
<section class="hero">
  <div class="eyebrow">PROGRAMA DE PARCEIROS</div>
  <h1>Partilhe o Mukanda.<br><em>Acumule ganhos.</em></h1>
  <p>Divulgue o Mukanda através do seu link individual, acompanhe os clientes confirmados e consulte as suas comissões num só lugar.</p>
  <div class="hero-actions"><a class="button primary" href="{{ url_for('register') }}">Quero participar</a><a class="button ghost" href="{{ url_for('login') }}">Já tenho conta</a></div>
  <div class="hero-note"><span class="dot"></span> Contas sujeitas a aprovação do Mukanda</div>
</section>
<section class="feature-grid">
  <article class="feature"><span class="feature-icon">↗</span><h3>Link individual</h3><p>Receba um endereço próprio para divulgar o Mukanda.</p></article>
  <article class="feature"><span class="feature-icon">▤</span><h3>Painel pessoal</h3><p>Consulte os clientes e as comissões associadas à sua conta.</p></article>
  <article class="feature"><span class="feature-icon">Kz</span><h3>Ganhos acumulados</h3><p>A meta continua de mês para mês. Os resultados não desaparecem no fim do mês.</p></article>
</section>
<div class="notice"><strong>Como funciona:</strong> solicita uma conta, aguarda aprovação e recebe um código privado de acesso. O nome da conta não é suficiente para entrar.</div>
{% endblock %}
""",
    'login.html': r"""{% extends 'base.html' %}{% block title %}Entrar · Mukanda{% endblock %}{% block content %}
<section class="form-wrap"><div class="eyebrow">ÁREA DO PARCEIRO</div><h1>Bem-vindo de volta.</h1><p class="muted">Entra com o nome da tua conta e o código privado que recebeste após a aprovação.</p>
<form method="post" class="panel form-panel"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}"><label>Nome da conta<input name="name" maxlength="80" required autocomplete="username"></label><label>Código privado<input name="access_code" required autocomplete="current-password" type="password"></label><button class="button primary full">Entrar no painel</button></form><p class="form-foot">Ainda não tens conta? <a href="{{ url_for('register') }}">Solicitar acesso</a></p></section>
{% endblock %}
""",
    'owner_dashboard.html': r"""{% extends 'base.html' %}{% block title %}Manutenção · Mukanda{% endblock %}{% block content %}
<div class="page-head"><div><div class="eyebrow">ADMINISTRAÇÃO PRIVADA</div><h1>Painel do proprietário</h1><p class="muted">Gestão de parceiros, clientes, comissões e levantamentos.</p></div><span class="status-pill dark-pill">Dono</span></div>
{% set creds = session.pop('new_partner_credentials', None) %}{% if creds %}<div class="credential-box"><strong>Credenciais novas — entrega ao parceiro com segurança</strong><p>Conta: <b>{{ creds.name }}</b> · Link de referência: <code>{{ creds.slug }}</code></p><p>Código privado: <code class="secret-code">{{ creds.code }}</code></p><small>Este código só é apresentado agora. Copia-o antes de sair desta página.</small></div>{% endif %}
<section class="stats-grid"><article class="stat"><span>Parceiros ativos</span><strong>{{ partners|length }}</strong></article><article class="stat"><span>Pedidos pendentes</span><strong>{{ requests|length }}</strong></article><article class="stat"><span>Vendas registadas</span><strong>{{ '{:,.0f}'.format(total_sales).replace(',', ' ') }} <small>Kz</small></strong></article><article class="stat highlight"><span>Comissões calculadas</span><strong>{{ '{:,.0f}'.format(total_commissions).replace(',', ' ') }} <small>Kz</small></strong></article></section>
<section class="panel"><div class="eyebrow">INTEGRAÇÃO DO LINK</div><h2>Endereço do Mukanda principal</h2><p class="muted">Coloca aqui o endereço atual do gerador de CVs. Os links dos parceiros acrescentam automaticamente o parâmetro <code>?parceiro=slug</code>.</p><form method="post" action="{{ url_for('set_main_url') }}" class="inline-form"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}"><input name="mukanda_url" type="url" placeholder="https://mukanda.onrender.com" value="{{ main_url }}"><button class="button dark">Guardar endereço</button></form></section>
<section class="panel"><div class="section-head"><div><div class="eyebrow">NOVAS SOLICITAÇÕES</div><h2>Contas para aprovar</h2></div><span class="count">{{ requests|length }} pendentes</span></div><div class="table-scroll"><table><thead><tr><th>Nome</th><th>Empresa</th><th>Pedido</th><th>Ação</th></tr></thead><tbody>{% for r in requests %}<tr><td>{{ r.name }}</td><td>{{ r.company or '—' }}</td><td>{{ r.created_at.strftime('%d/%m/%Y') }}</td><td class="actions"><form method="post" action="{{ url_for('approve_request', req_id=r.id) }}"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}"><button class="mini-button approve">Aprovar</button></form><form method="post" action="{{ url_for('reject_request', req_id=r.id) }}"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}"><button class="mini-button reject">Rejeitar</button></form></td></tr>{% else %}<tr><td colspan="4" class="empty">Não há pedidos pendentes.</td></tr>{% endfor %}</tbody></table></div></section>
<section class="panel"><div class="eyebrow">LIGAÇÃO AO REGISTO ATUAL DO MUKANDA</div><h2>Parceiros autorizados</h2><p class="muted">O código atual do registo de pagamentos mantém uma lista de parceiros aprovados. Copia esta lista e atualiza a função <code>definirParceirosAprovados</code> no Apps Script do Mukanda sempre que aprovares novos parceiros, até concluirmos a sincronização automática.</p><div class="copyline"><input readonly id="approvedSlugs" value="{{ approved_slugs }}"><button class="button dark" type="button" onclick="navigator.clipboard.writeText(document.getElementById('approvedSlugs').value).then(()=>this.textContent='Copiado!').catch(()=>document.getElementById('approvedSlugs').select())">Copiar lista</button></div></section>
<section class="panel"><div class="eyebrow">ADICIONAR MANUALMENTE</div><h2>Criar conta de parceiro</h2><form method="post" action="{{ url_for('create_partner') }}" class="form-grid"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}"><label>Nome da conta<input name="name" required maxlength="80"></label><label>Empresa <span class="optional">(opcional)</span><input name="company" maxlength="120"></label><div class="form-end"><button class="button primary">Criar parceiro</button></div></form></section>
<section class="panel"><div class="eyebrow">REGISTO DE CLIENTES</div><h2>Adicionar cliente confirmado</h2><p class="muted">Usa uma referência única por cliente/pagamento. Só regista aqui clientes cujo pagamento já foi confirmado.</p><form method="post" action="{{ url_for('add_client') }}" class="form-grid"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}"><label>Parceiro<select name="partner_id" required><option value="">Selecionar parceiro</option>{% for p in partners if p.status == 'approved' %}<option value="{{ p.id }}">{{ p.name }} · {{ p.slug }}</option>{% endfor %}</select></label><label>Nome do cliente<input name="client_name" required maxlength="120"></label><label>Referência única<input name="reference" required maxlength="100" placeholder="Ex.: MK-2026-0001"></label><label>Valor pago (Kz)<input name="amount" type="number" min="0" step="1" required></label><div class="form-end"><button class="button primary">Registar cliente e comissão</button></div></form></section>
<section class="panel"><div class="section-head"><div><div class="eyebrow">PARCEIROS</div><h2>Contas existentes</h2></div><span class="count">{{ partners|length }} contas</span></div><div class="table-scroll"><table><thead><tr><th>Parceiro</th><th>Link / slug</th><th>Clientes</th><th>Comissão</th><th>Acesso</th></tr></thead><tbody>{% for p in partners %}<tr><td><b>{{ p.name }}</b><small class="subline">{{ p.company or 'Sem empresa' }}</small></td><td><code>{{ p.slug }}</code></td><td>{{ p.clients|selectattr('status','equalto','confirmed')|list|length }}</td><td class="money">{{ '{:,.0f}'.format(p.clients|selectattr('status','equalto','confirmed')|sum(attribute='commission')).replace(',', ' ') }} Kz</td><td><form method="post" action="{{ url_for('reset_partner_code', partner_id=p.id) }}"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}"><button class="mini-button">Gerar novo código</button></form></td></tr>{% else %}<tr><td colspan="5" class="empty">Ainda não existem parceiros.</td></tr>{% endfor %}</tbody></table></div></section>
<section class="panel"><div class="section-head"><div><div class="eyebrow">PEDIDOS FINANCEIROS</div><h2>Levantamentos</h2></div></div><div class="table-scroll"><table><thead><tr><th>Parceiro</th><th>Data</th><th>Valor</th><th>Estado / ação</th></tr></thead><tbody>{% for x in payouts %}<tr><td>{{ x.partner.name }}</td><td>{{ x.requested_at.strftime('%d/%m/%Y') }}</td><td class="money">{{ '{:,.0f}'.format(x.amount).replace(',', ' ') }} Kz</td><td>{% if x.status == 'requested' %}<div class="actions"><form method="post" action="{{ url_for('update_payout', payout_id=x.id) }}"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}"><input type="hidden" name="action" value="paid"><button class="mini-button approve">Marcar pago</button></form><form method="post" action="{{ url_for('update_payout', payout_id=x.id) }}"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}"><input type="hidden" name="action" value="reject"><button class="mini-button reject">Rejeitar</button></form></div>{% else %}<span class="tag {{ x.status }}">{{ {'paid':'Pago','rejected':'Rejeitado'}.get(x.status,x.status) }}</span>{% endif %}</td></tr>{% else %}<tr><td colspan="4" class="empty">Ainda não há pedidos de levantamento.</td></tr>{% endfor %}</tbody></table></div></section>
<section class="panel"><div class="eyebrow">CLIENTES REGISTADOS</div><h2>Últimos registos</h2><div class="table-scroll"><table><thead><tr><th>Cliente</th><th>Parceiro</th><th>Referência</th><th>Valor</th><th>Comissão</th></tr></thead><tbody>{% for c in clients %}<tr><td>{{ c.client_name }}</td><td>{{ c.partner.name }}</td><td>{{ c.reference }}</td><td>{{ '{:,.0f}'.format(c.amount).replace(',', ' ') }} Kz</td><td class="money">{{ '{:,.0f}'.format(c.commission).replace(',', ' ') }} Kz</td></tr>{% else %}<tr><td colspan="5" class="empty">Sem clientes registados.</td></tr>{% endfor %}</tbody></table></div></section>
{% endblock %}
""",
    'owner_login.html': r"""{% extends 'base.html' %}{% block title %}Manutenção · Mukanda{% endblock %}{% block content %}
<section class="form-wrap"><div class="eyebrow">ÁREA RESERVADA</div><h1>Manutenção do sistema</h1><p class="muted">Acesso exclusivo ao responsável do Mukanda. Não aceda sem autorização.</p>
<form method="post" action="{{ url_for('owner_auth') }}" class="panel form-panel"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}"><label>Código do proprietário<input name="owner_code" type="password" required autocomplete="current-password"></label><button class="button dark full">Aceder à manutenção</button></form></section>
{% endblock %}
""",
    'register.html': r"""{% extends 'base.html' %}{% block title %}Criar conta · Mukanda{% endblock %}{% block content %}
<section class="form-wrap"><div class="eyebrow">NOVO PARCEIRO</div><h1>Solicitar uma conta</h1><p class="muted">Só precisamos do nome da conta. O nome da empresa é opcional. O acesso será ativado depois da aprovação.</p>
<form method="post" class="panel form-panel"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}"><label>Nome da conta<input name="name" maxlength="80" required placeholder="Ex.: João Silva"></label><label>Nome da empresa <span class="optional">(opcional)</span><input name="company" maxlength="120" placeholder="Ex.: Agência Exemplo"></label><button class="button primary full">Enviar pedido</button></form><p class="form-foot">Já tens conta? <a href="{{ url_for('login') }}">Entrar</a></p></section>
{% endblock %}
""",
}
STYLE_CSS = r""":root{--ink:#171717;--red:#b51d2a;--cream:#f5f2ec;--paper:#fff;--muted:#77736d;--line:#e8e3dc;--green:#247a52;--shadow:0 12px 32px rgba(30,24,18,.06)}*{box-sizing:border-box}body{margin:0;background:var(--cream);color:var(--ink);font-family:Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;font-size:15px;line-height:1.5}.topbar{height:72px;background:#151515;color:#fff;display:flex;align-items:center;padding:0 max(22px,calc((100% - 1120px)/2));gap:28px;position:relative}.brand{display:flex;align-items:center;gap:10px;color:#fff;text-decoration:none;font-weight:850;letter-spacing:.12em;font-size:16px}.brand-mark{display:grid;place-items:center;width:34px;height:34px;background:var(--red);border-radius:9px;font-size:20px;letter-spacing:0}.topbar nav{margin-left:auto;display:flex;gap:20px;align-items:center}.topbar nav a{color:#e8e5e1;text-decoration:none;font-size:13px}.topbar nav .nav-cta{background:var(--red);padding:9px 14px;border-radius:7px;color:white}.maintenance{position:absolute;top:0;right:12px;transform:translateY(-1px);font-size:9px;color:#8e8983;text-decoration:none;letter-spacing:.04em}.container{max-width:1120px;margin:0 auto;padding:44px 22px 70px;min-height:calc(100vh - 130px)}footer{text-align:center;color:#918b82;padding:22px;font-size:12px;border-top:1px solid var(--line)}h1,h2,h3,p{margin-top:0}h1{font-size:clamp(34px,5vw,54px);line-height:1.05;letter-spacing:-.045em;margin-bottom:14px}h1 em{font-style:normal;color:var(--red)}h2{font-size:23px;letter-spacing:-.025em;margin-bottom:12px}h3{font-size:17px;margin-bottom:6px}.hero{padding:65px 7%;background:#171717;color:white;border-radius:18px;position:relative;overflow:hidden}.hero:after{content:"M";position:absolute;right:4%;bottom:-105px;font-size:340px;line-height:1;color:rgba(255,255,255,.035);font-weight:900;pointer-events:none}.hero p{max-width:570px;color:#c5c0b9;font-size:16px}.eyebrow{font-size:10px;letter-spacing:.17em;font-weight:800;color:var(--red);margin-bottom:12px}.hero .eyebrow{color:#e17a81}.hero-actions{display:flex;gap:10px;flex-wrap:wrap;margin:27px 0 20px}.button{display:inline-flex;align-items:center;justify-content:center;border:0;border-radius:8px;padding:12px 18px;font-weight:750;text-decoration:none;cursor:pointer;font-size:13px;min-height:43px}.button:disabled{opacity:.42;cursor:not-allowed}.primary{background:var(--red);color:#fff}.dark{background:#171717;color:#fff}.ghost{border:1px solid #55514d;color:white;background:transparent}.full{width:100%}.hero-note{font-size:12px;color:#b8b3ac}.dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:#60bd88;margin-right:7px}.feature-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:20px 0}.feature,.panel,.stat{background:var(--paper);border:1px solid var(--line);border-radius:13px;box-shadow:var(--shadow)}.feature{padding:22px}.feature p{color:var(--muted);font-size:13px;margin:0}.feature-icon{display:grid;place-items:center;width:34px;height:34px;border-radius:9px;background:#f9e9ea;color:var(--red);font-size:19px;margin-bottom:16px}.notice{padding:16px 18px;background:#eee8df;border-radius:10px;color:#5f574e;font-size:13px}.form-wrap{max-width:500px;margin:35px auto}.form-wrap h1{font-size:39px}.muted{color:var(--muted)}.panel{padding:23px;margin:17px 0}.form-panel{padding:24px}.form-panel label,.form-grid label{display:block;font-size:12px;font-weight:750;margin-bottom:16px}.optional{font-weight:400;color:var(--muted)}input,select{width:100%;margin-top:7px;border:1px solid #ddd7ce;border-radius:8px;padding:12px 13px;background:#fff;color:var(--ink);font:inherit;font-size:14px;min-width:0}input:focus,select:focus{outline:2px solid #e9b6ba;border-color:var(--red)}.form-foot{text-align:center;font-size:13px;color:var(--muted)}a{color:var(--red)}.messages{margin-bottom:16px}.alert{padding:12px 15px;border-radius:9px;font-size:13px;margin-bottom:8px}.alert.success{background:#e6f3eb;color:#1d6845}.alert.error{background:#fae9e9;color:#8f2028}.page-head{display:flex;justify-content:space-between;align-items:center;margin-bottom:24px;gap:15px}.page-head h1{font-size:37px;margin-bottom:7px}.page-head p{margin:0}.status-pill,.tag{display:inline-flex;border-radius:30px;padding:6px 11px;background:#e5f3e9;color:#237449;font-size:11px;font-weight:800}.dark-pill{background:#222;color:#fff}.stats-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}.stat{padding:18px}.stat>span{display:block;color:var(--muted);font-size:12px;margin-bottom:8px}.stat strong{display:block;font-size:27px;letter-spacing:-.04em;line-height:1.2}.stat strong small{font-size:12px;font-weight:650;letter-spacing:0}.stat>small{display:block;color:var(--muted);font-size:11px;margin-top:7px}.stat.highlight{border-color:#e7b8bc;background:#fffafa}.progress-panel{padding:25px}.split,.section-head{display:flex;align-items:center;justify-content:space-between;gap:15px}.split h2{font-size:28px;margin:0}.split h2 span{font-size:15px;color:var(--muted);font-weight:500}.progress-percent{font-weight:850;color:var(--red)}.progress{height:9px;background:#eee9e2;border-radius:20px;overflow:hidden;margin:18px 0 10px}.progress span{height:100%;display:block;background:var(--red);border-radius:20px}.inline-note{margin-left:12px}.link-panel{display:grid;grid-template-columns:1fr;gap:10px}.copyline{display:flex;gap:9px}.copyline input{margin:0;background:#f8f6f2;font-size:12px}.copyline button{white-space:nowrap}.section-head{margin-bottom:14px}.section-head h2{margin:0}.count{font-size:11px;color:var(--muted)}.table-scroll{overflow-x:auto}table{width:100%;border-collapse:collapse;white-space:nowrap;font-size:12px}th{text-align:left;color:#8b857d;font-size:10px;letter-spacing:.08em;text-transform:uppercase;padding:12px 10px;border-bottom:1px solid var(--line)}td{padding:13px 10px;border-bottom:1px solid #f0ede8}tbody tr:last-child td{border-bottom:0}.money{font-weight:800;color:#236e4a}.empty{text-align:center;color:var(--muted);padding:25px}.tag.requested{background:#fff0d9;color:#8b5a12}.tag.rejected{background:#f9e5e5;color:#9a3030}.inline-form{display:flex;gap:10px}.inline-form input{margin:0}.form-grid{display:grid;grid-template-columns:1fr 1fr;gap:0 14px}.form-grid label{margin-bottom:12px}.form-end{grid-column:1/-1}.actions{display:flex;gap:6px;align-items:center}.actions form{margin:0}.mini-button{border:1px solid #ded8cf;background:#fff;border-radius:6px;padding:7px 9px;font-size:11px;font-weight:750;cursor:pointer}.mini-button.approve{background:#e8f4ec;color:#216c45;border-color:#d2e8d8}.mini-button.reject{background:#fbebeb;color:#9a3030;border-color:#f0d4d4}.subline{display:block;color:var(--muted);font-size:10px;margin-top:3px}.credential-box{padding:18px;background:#fff7e8;border:1px solid #efd8ad;border-radius:11px;margin:16px 0}.credential-box p{margin:8px 0}.credential-box small{color:#7c6b4f}.secret-code{font-size:15px;background:#fff;padding:6px 9px;border-radius:5px;user-select:all;word-break:break-all}.credential-box code{background:#fff;padding:3px 6px;border-radius:4px}.notice code{font-size:12px}@media(max-width:760px){.topbar{padding:0 15px;height:64px;gap:10px}.topbar nav{gap:11px}.topbar nav a{font-size:12px}.maintenance{right:5px;font-size:8px}.container{padding:26px 14px 48px}.hero{padding:42px 24px}.feature-grid{grid-template-columns:1fr}.stats-grid{grid-template-columns:repeat(2,1fr)}.stat{padding:15px}.stat strong{font-size:22px}.panel{padding:17px}.page-head h1{font-size:31px}.form-grid{grid-template-columns:1fr}.form-end{grid-column:auto}.inline-form{flex-direction:column}.copyline{flex-direction:column}.copyline button{width:100%}.inline-note{display:block;margin:8px 0 0}.split h2{font-size:23px}}
"""

app = Flask(__name__, static_folder=None)
app.jinja_loader = DictLoader(TEMPLATES)
# O Render usa um proxy: sem isto os links dos parceiros saem com http://
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)
raw_db = os.environ.get('DATABASE_URL', '').strip()
if not raw_db:
    raise RuntimeError('Configure DATABASE_URL no Render com a ligação PostgreSQL persistente.')
if raw_db.startswith('postgres://'):
    raw_db = raw_db.replace('postgres://', 'postgresql://', 1)
if raw_db.startswith('postgresql://'):
    raw_db = raw_db.replace('postgresql://', 'postgresql+psycopg2://', 1)
app.config['SQLALCHEMY_DATABASE_URI'] = raw_db
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
# Keep sessions stable across restarts without exposing a separate third Render variable.
# OWNER_CODE must be a long, private value; change it if you suspect exposure.
owner_code_config = os.environ.get('OWNER_CODE', '').strip()
if len(owner_code_config) < 16:
    raise RuntimeError('Configure OWNER_CODE no Render com pelo menos 16 caracteres antes de iniciar o serviço.')
owner_seed = owner_code_config.encode()
app.config['SECRET_KEY'] = hashlib.sha256(b'mukanda-partner-portal-session-v1:' + owner_seed).hexdigest()
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = os.environ.get('COOKIE_SECURE', 'true').lower() == 'true'
app.config['PERMANENT_SESSION_LIFETIME'] = 60 * 60 * 24 * 14

# A base de dados gratuita adormece: testa a ligação antes de a usar.
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {'pool_pre_ping': True, 'pool_recycle': 280}

db = SQLAlchemy(app)
csrf = CSRFProtect(app)

class Setting(db.Model):
    __tablename__ = 'portal_settings'
    key = db.Column(db.String(80), primary_key=True)
    value = db.Column(db.Text, nullable=False, default='')

class Partner(db.Model):
    __tablename__ = 'portal_partners'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    name_key = db.Column(db.String(90), unique=True, nullable=False, index=True)
    company = db.Column(db.String(120), nullable=False, default='')
    slug = db.Column(db.String(48), unique=True, nullable=False, index=True)
    access_hash = db.Column(db.String(255), nullable=False)
    status = db.Column(db.String(20), nullable=False, default='approved')
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

class SignupRequest(db.Model):
    __tablename__ = 'portal_signup_requests'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    name_key = db.Column(db.String(90), unique=True, nullable=False, index=True)
    company = db.Column(db.String(120), nullable=False, default='')
    status = db.Column(db.String(20), nullable=False, default='pending')
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

class Client(db.Model):
    __tablename__ = 'portal_clients'
    id = db.Column(db.Integer, primary_key=True)
    partner_id = db.Column(db.Integer, db.ForeignKey('portal_partners.id'), nullable=False, index=True)
    client_name = db.Column(db.String(120), nullable=False)
    reference = db.Column(db.String(100), nullable=False, unique=True)
    amount = db.Column(db.Integer, nullable=False, default=0)
    status = db.Column(db.String(20), nullable=False, default='confirmed')
    commission = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    confirmed_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    partner = db.relationship('Partner', backref=db.backref('clients', lazy=True))

class ReferralClick(db.Model):
    __tablename__ = 'portal_referral_clicks'
    id = db.Column(db.Integer, primary_key=True)
    partner_id = db.Column(db.Integer, db.ForeignKey('portal_partners.id'), nullable=False, index=True)
    clicked_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    source = db.Column(db.String(120), nullable=False, default='')
    partner = db.relationship('Partner', backref=db.backref('clicks', lazy=True))

class Payout(db.Model):
    __tablename__ = 'portal_payouts'
    id = db.Column(db.Integer, primary_key=True)
    partner_id = db.Column(db.Integer, db.ForeignKey('portal_partners.id'), nullable=False, index=True)
    amount = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), nullable=False, default='requested')
    requested_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    paid_at = db.Column(db.DateTime)
    note = db.Column(db.String(250), nullable=False, default='')
    partner = db.relationship('Partner', backref=db.backref('payouts', lazy=True))


def clean_name(value, limit=80):
    value = re.sub(r'[<>\x00-\x1f]', '', (value or '')).strip()
    return re.sub(r'\s+', ' ', value)[:limit]

def name_key(value):
    return clean_name(value).casefold()

def make_slug(value):
    import unicodedata
    s = unicodedata.normalize('NFKD', clean_name(value)).encode('ascii', 'ignore').decode().lower()
    s = re.sub(r'[^a-z0-9]+', '-', s).strip('-')[:38]
    return s or 'parceiro'

def owner_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get('owner_ok'):
            return redirect(url_for('owner_login'))
        return fn(*args, **kwargs)
    return wrapped

def partner_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get('partner_id'):
            return redirect(url_for('login'))
        p = db.session.get(Partner, session['partner_id'])
        if not p or p.status != 'approved':
            session.pop('partner_id', None)
            return redirect(url_for('login'))
        return fn(*args, **kwargs)
    return wrapped

def current_partner():
    return db.session.get(Partner, session.get('partner_id')) if session.get('partner_id') else None

def partner_stats(partner):
    clients = Client.query.filter_by(partner_id=partner.id, status='confirmed').all()
    total_clients = len(clients)
    total_earned = sum(c.commission for c in clients)
    paid_out = db.session.query(func.coalesce(func.sum(Payout.amount), 0)).filter_by(partner_id=partner.id, status='paid').scalar() or 0
    reserved = db.session.query(func.coalesce(func.sum(Payout.amount), 0)).filter_by(partner_id=partner.id, status='requested').scalar() or 0
    balance = max(0, total_earned - int(paid_out) - int(reserved))
    month_clients = sum(1 for c in clients if c.confirmed_at and c.confirmed_at.year == datetime.utcnow().year and c.confirmed_at.month == datetime.utcnow().month)
    return {'clients': total_clients, 'earned': total_earned, 'paid': int(paid_out), 'reserved': int(reserved), 'balance': balance, 'month_clients': month_clients, 'clicks': ReferralClick.query.filter_by(partner_id=partner.id).count(), 'can_withdraw': total_clients >= 20 and balance > 0}

@app.context_processor
def inject_globals():
    return {'current_partner': current_partner(), 'year': datetime.utcnow().year}

@app.route('/')
def home():
    if session.get('partner_id'):
        return redirect(url_for('dashboard'))
    return render_template('home.html')

@app.route('/registar', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = clean_name(request.form.get('name'))
        company = clean_name(request.form.get('company'), 120)
        key = name_key(name)
        if len(name) < 2:
            flash('Escreva um nome válido.', 'error')
        elif Partner.query.filter_by(name_key=key).first() or SignupRequest.query.filter_by(name_key=key, status='pending').first():
            flash('Esse nome já existe ou está em análise. Escolha outro nome.', 'error')
        else:
            old_request = SignupRequest.query.filter_by(name_key=key, status='rejected').first()
            if old_request:
                old_request.name = name; old_request.company = company; old_request.status = 'pending'; old_request.created_at = datetime.utcnow()
            else:
                db.session.add(SignupRequest(name=name, name_key=key, company=company))
            db.session.commit()
            flash('Pedido enviado. A conta ficará disponível depois da aprovação do Mukanda.', 'success')
            return redirect(url_for('home'))
    return render_template('register.html')

@app.route('/entrar', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        name = clean_name(request.form.get('name'))
        code = (request.form.get('access_code') or '').strip()
        p = Partner.query.filter_by(name_key=name_key(name), status='approved').first()
        if p and code and check_password_hash(p.access_hash, code):
            session.clear(); session.permanent = True; session['partner_id'] = p.id
            return redirect(url_for('dashboard'))
        flash('Nome ou código de acesso incorreto.', 'error')
    return render_template('login.html')

@app.route('/sair')
def logout():
    session.clear(); return redirect(url_for('home'))

@app.route('/painel')
@partner_required
def dashboard():
    p = current_partner(); stats = partner_stats(p)
    clients = Client.query.filter_by(partner_id=p.id, status='confirmed').order_by(Client.confirmed_at.desc()).limit(50).all()
    payouts = Payout.query.filter_by(partner_id=p.id).order_by(Payout.requested_at.desc()).limit(20).all()
    return render_template('dashboard.html', p=p, stats=stats, clients=clients, payouts=payouts, referral_url=referral_url(p.slug))

def main_mukanda_url(slug):
    base = Setting.query.filter_by(key='mukanda_url').first()
    main = (base.value if base else '').strip()
    if not main:
        return ''
    parts = urlparse(main)
    q = dict(parse_qsl(parts.query, keep_blank_values=True))
    q['parceiro'] = slug
    return urlunparse((parts.scheme, parts.netloc, parts.path, parts.params, urlencode(q), parts.fragment))

def referral_url(slug):
    # Sempre usa o endereço do portal como intermediário para registar o clique.
    return url_for('referral_redirect', slug=slug, _external=True)

@app.route('/r/<slug>')
def referral_redirect(slug):
    p = Partner.query.filter_by(slug=slug, status='approved').first_or_404()
    db.session.add(ReferralClick(partner_id=p.id, source=clean_name(request.headers.get('Referer', ''), 120)))
    db.session.commit()
    target = main_mukanda_url(p.slug)
    if not target:
        flash('O endereço do Mukanda principal ainda precisa de ser configurado pelo administrador.', 'error')
        return redirect(url_for('home'))
    return redirect(target, code=302)

@app.route('/levantar', methods=['POST'])
@partner_required
def request_payout():
    p = current_partner(); stats = partner_stats(p)
    if not stats['can_withdraw']:
        flash('O levantamento fica disponível depois de 20 clientes confirmados e com saldo positivo.', 'error')
    else:
        db.session.add(Payout(partner_id=p.id, amount=stats['balance'], status='requested'))
        db.session.commit()
        flash('Pedido de levantamento enviado ao Mukanda.', 'success')
    return redirect(url_for('dashboard'))

@app.route('/manutencao')
def owner_login():
    if session.get('owner_ok'):
        return redirect(url_for('owner_dashboard'))
    return render_template('owner_login.html')

@app.route('/manutencao/entrar', methods=['POST'])
def owner_auth():
    expected = os.environ.get('OWNER_CODE', '')
    supplied = request.form.get('owner_code', '')
    if expected and hmac.compare_digest(supplied.encode(), expected.encode()):
        session.clear(); session.permanent = True; session['owner_ok'] = True
        return redirect(url_for('owner_dashboard'))
    flash('Código do proprietário incorreto ou ainda não configurado.', 'error')
    return redirect(url_for('owner_login'))

@app.route('/manutencao/sair')
def owner_logout():
    session.clear(); return redirect(url_for('home'))

@app.route('/manutencao/painel')
@owner_required
def owner_dashboard():
    partners = Partner.query.order_by(Partner.created_at.desc()).all()
    requests = SignupRequest.query.filter_by(status='pending').order_by(SignupRequest.created_at.asc()).all()
    clients = Client.query.order_by(Client.confirmed_at.desc()).limit(100).all()
    payouts = Payout.query.order_by(Payout.requested_at.desc()).limit(100).all()
    total_sales = db.session.query(func.coalesce(func.sum(Client.amount), 0)).filter_by(status='confirmed').scalar() or 0
    total_commissions = db.session.query(func.coalesce(func.sum(Client.commission), 0)).filter_by(status='confirmed').scalar() or 0
    main_url = Setting.query.filter_by(key='mukanda_url').first()
    approved_slugs = ','.join(p.slug for p in partners if p.status == 'approved')
    return render_template('owner_dashboard.html', partners=partners, requests=requests, clients=clients, payouts=payouts, total_sales=int(total_sales), total_commissions=int(total_commissions), main_url=main_url.value if main_url else '', approved_slugs=approved_slugs)

@app.route('/manutencao/configurar-link', methods=['POST'])
@owner_required
def set_main_url():
    value = (request.form.get('mukanda_url') or '').strip()
    if value and (urlparse(value).scheme not in ('http', 'https') or not urlparse(value).netloc):
        flash('Introduza um endereço completo, começando por https://.', 'error')
    else:
        row = Setting.query.filter_by(key='mukanda_url').first()
        if not row: row = Setting(key='mukanda_url', value=''); db.session.add(row)
        row.value = value; db.session.commit()
        flash('Endereço do Mukanda principal atualizado.', 'success')
    return redirect(url_for('owner_dashboard'))

@app.route('/manutencao/aprovar/<int:req_id>', methods=['POST'])
@owner_required
def approve_request(req_id):
    r = db.session.get(SignupRequest, req_id)
    if not r or r.status != 'pending': abort(404)
    if Partner.query.filter_by(name_key=r.name_key).first():
        flash('Já existe uma conta com esse nome.', 'error'); return redirect(url_for('owner_dashboard'))
    code = secrets.token_urlsafe(9)
    slug = make_slug(r.name)
    if Partner.query.filter_by(slug=slug).first(): slug = f'{slug}-{secrets.token_hex(2)}'
    p = Partner(name=r.name, name_key=r.name_key, company=r.company, slug=slug, access_hash=generate_password_hash(code), status='approved')
    db.session.add(p); r.status = 'approved'; db.session.commit()
    session['new_partner_credentials'] = {'name': p.name, 'code': code, 'slug': p.slug}
    flash('Conta aprovada. Copie o código de acesso apresentado no topo do painel; ele não volta a ser mostrado.', 'success')
    return redirect(url_for('owner_dashboard'))

@app.route('/manutencao/rejeitar/<int:req_id>', methods=['POST'])
@owner_required
def reject_request(req_id):
    r = db.session.get(SignupRequest, req_id)
    if r and r.status == 'pending': r.status = 'rejected'; db.session.commit()
    flash('Pedido rejeitado.', 'success'); return redirect(url_for('owner_dashboard'))

@app.route('/manutencao/criar-parceiro', methods=['POST'])
@owner_required
def create_partner():
    name = clean_name(request.form.get('name')); company = clean_name(request.form.get('company'), 120)
    key = name_key(name)
    if len(name) < 2 or Partner.query.filter_by(name_key=key).first():
        flash('Nome inválido ou já utilizado.', 'error'); return redirect(url_for('owner_dashboard'))
    slug = make_slug(name)
    if Partner.query.filter_by(slug=slug).first(): slug = f'{slug}-{secrets.token_hex(2)}'
    code = secrets.token_urlsafe(9)
    p = Partner(name=name, name_key=key, company=company, slug=slug, access_hash=generate_password_hash(code))
    db.session.add(p); db.session.commit()
    session['new_partner_credentials'] = {'name': p.name, 'code': code, 'slug': p.slug}
    flash('Parceiro criado. Copie o código de acesso apresentado no topo do painel.', 'success')
    return redirect(url_for('owner_dashboard'))

@app.route('/manutencao/adicionar-cliente', methods=['POST'])
@owner_required
def add_client():
    partner = db.session.get(Partner, request.form.get('partner_id', type=int))
    name = clean_name(request.form.get('client_name'), 120)
    ref = clean_name(request.form.get('reference'), 100)
    amount = request.form.get('amount', type=int)
    if not partner or not name or not ref or amount is None or amount < 0:
        flash('Verifique parceiro, nome, referência e valor.', 'error'); return redirect(url_for('owner_dashboard'))
    if Client.query.filter_by(reference=ref).first():
        flash('Essa referência já foi registada. Evite duplicar clientes.', 'error'); return redirect(url_for('owner_dashboard'))
    commission = round(amount * 0.15)
    db.session.add(Client(partner_id=partner.id, client_name=name, reference=ref, amount=amount, commission=commission))
    db.session.commit(); flash(f'Cliente confirmado. Comissão registada: {commission:,} Kz.'.replace(',', ' '), 'success')
    return redirect(url_for('owner_dashboard'))

@app.route('/manutencao/levantamento/<int:payout_id>', methods=['POST'])
@owner_required
def update_payout(payout_id):
    payout = db.session.get(Payout, payout_id)
    action = request.form.get('action')
    if not payout or payout.status != 'requested': abort(404)
    if action == 'paid':
        payout.status = 'paid'; payout.paid_at = datetime.utcnow(); payout.note = clean_name(request.form.get('note'), 250)
        flash('Levantamento marcado como pago.', 'success')
    elif action == 'reject':
        payout.status = 'rejected'; payout.note = clean_name(request.form.get('note'), 250)
        flash('Pedido de levantamento rejeitado; o saldo foi libertado.', 'success')
    db.session.commit(); return redirect(url_for('owner_dashboard'))

@app.route('/manutencao/parceiro/<int:partner_id>/novo-codigo', methods=['POST'])
@owner_required
def reset_partner_code(partner_id):
    p = db.session.get(Partner, partner_id)
    if not p: abort(404)
    code = secrets.token_urlsafe(9); p.access_hash = generate_password_hash(code); db.session.commit()
    session['new_partner_credentials'] = {'name': p.name, 'code': code, 'slug': p.slug}
    flash('Novo código criado. Copie-o agora; não será mostrado novamente.', 'success')
    return redirect(url_for('owner_dashboard'))

@app.route('/api/pagamento-confirmado', methods=['POST'])
@csrf.exempt
def api_confirmed_payment():
    # Server-to-server endpoint: call only after the Mukanda payment is manually confirmed.
    expected = os.environ.get('OWNER_CODE', '')
    auth = request.headers.get('Authorization', '')
    supplied = auth[7:] if auth.lower().startswith('bearer ') else ''
    if not expected or not hmac.compare_digest(supplied.encode(), expected.encode()):
        return {'ok': False, 'error': 'unauthorized'}, 401
    data = request.get_json(silent=True) or {}
    slug = clean_name(data.get('parceiro'), 48).lower()
    client_name = clean_name(data.get('nome_cliente'), 120)
    reference = clean_name(data.get('referencia'), 100)
    amount = data.get('valor')
    partner = Partner.query.filter_by(slug=slug, status='approved').first()
    if not partner or not client_name or not reference or isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
        return {'ok': False, 'error': 'invalid_data'}, 400
    if Client.query.filter_by(reference=reference).first():
        return {'ok': True, 'status': 'duplicate'}, 200
    commission = round(amount * 0.15)
    db.session.add(Client(partner_id=partner.id, client_name=client_name, reference=reference, amount=amount, commission=commission))
    db.session.commit()
    return {'ok': True, 'status': 'registered', 'partner': partner.slug, 'commission': commission}, 201

@app.route('/saude')
def health():
    try:
        db.session.execute(sql_text('SELECT 1'))
        return {'status': 'ok', 'database': 'connected'}
    except Exception:
        return {'status': 'error', 'database': 'unavailable'}, 503

@app.route('/static/<path:filename>', endpoint='static')
def static_file(filename):
    if filename != 'style.css':
        abort(404)
    return Response(STYLE_CSS, mimetype='text/css')

@app.route('/favicon.ico')
def favicon():
    return '', 204

@app.errorhandler(CSRFError)
def csrf_expired(_):
    flash('A página esteve aberta muito tempo. Tente novamente.', 'error')
    return redirect(request.path if request.url_rule and 'GET' in request.url_rule.methods else url_for('home'))

@app.errorhandler(404)
def not_found(_):
    return render_template('error.html', message='A página que procuras não existe.'), 404

with app.app_context():
    db.create_all()

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=False)
