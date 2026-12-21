import os, re, hmac, secrets, hashlib
from datetime import datetime, date
from urllib.parse import urlparse, urlencode, urlunparse, parse_qsl
from functools import wraps

from flask import Flask, render_template, request, redirect, url_for, session, flash, abort
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import func, text as sql_text

# Resolve templates/static both when files are at repository root and when the
# project folder was uploaded as a nested directory in GitHub.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_CANDIDATES = [
    os.path.join(BASE_DIR, 'templates'),
    os.path.join(BASE_DIR, 'mukanda_portal_parceiros', 'templates'),
]
STATIC_CANDIDATES = [
    os.path.join(BASE_DIR, 'static'),
    os.path.join(BASE_DIR, 'mukanda_portal_parceiros', 'static'),
]
TEMPLATE_DIR = next((p for p in TEMPLATE_CANDIDATES if os.path.isdir(p)), TEMPLATE_CANDIDATES[0])
STATIC_DIR = next((p for p in STATIC_CANDIDATES if os.path.isdir(p)), STATIC_CANDIDATES[0])
app = Flask(__name__, template_folder=TEMPLATE_DIR, static_folder=STATIC_DIR)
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

db = SQLAlchemy(app)
CSRFProtect(app)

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

@app.errorhandler(404)
def not_found(_):
    return render_template('error.html', message='A página que procuras não existe.'), 404

with app.app_context():
    db.create_all()

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=False)
