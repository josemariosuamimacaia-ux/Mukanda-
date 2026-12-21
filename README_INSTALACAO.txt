MUKANDA — PORTAL DE PARCEIROS
============================

O QUE É
-------
Novo Web Service Flask independente do Mukanda gerador de CVs. Inclui:
- pedido de conta por nome e nome de empresa opcional;
- aprovação manual pelo dono;
- código privado gerado para cada parceiro (o nome sozinho NÃO é usado como palavra-passe);
- painel individual com clientes, comissões, meta acumulada de 20 clientes e pedidos de levantamento;
- links individuais com o parâmetro ?parceiro=slug, compatível com o parâmetro observado no código de registo do Mukanda;
- área de manutenção protegida por OWNER_CODE;
- registo manual de clientes confirmados e controlo de pagamentos;
- endpoint servidor-a-servidor para receber pagamentos confirmados do Mukanda principal.

ANTES DE PUBLICAR
-----------------
1. Cria um NOVO repositório GitHub, por exemplo: mukanda-portal-parceiros.
2. Envia TODOS os ficheiros deste ZIP para a RAIZ do repositório (não envies a pasta exterior).
3. No Render, cria New > Web Service e seleciona esse repositório.
4. Runtime: Python. Build Command: pip install -r requirements.txt
   Start Command: gunicorn app:app --workers 2 --threads 4 --timeout 120
5. Adiciona estas duas variáveis no Render:
   DATABASE_URL = URL PostgreSQL persistente. Podes usar a mesma base PostgreSQL já usada por outro serviço Mukanda, se quiseres; este portal cria tabelas próprias com prefixo portal_ para evitar misturar os registos.
   OWNER_CODE = cria um código longo, privado e difícil de adivinhar (mínimo 16 caracteres).
6. Não publiques OWNER_CODE no GitHub, não o coloques no HTML e não o envies aos parceiros.
7. Depois do deploy, abre /saude. Deve aparecer {"status":"ok","database":"connected"}.
8. Abre /manutencao e entra com OWNER_CODE.
9. No painel do dono, configura o endereço HTTPS do Mukanda principal. O portal passa a gerar links individuais que acrescentam ?parceiro=slug ao endereço principal.

BASE DE DADOS
-------------
O projeto usa o driver psycopg2-binary para PostgreSQL, instalado pelo requirements.txt.
A aplicação cria as tabelas automaticamente na primeira execução. DATABASE_URL deve apontar para PostgreSQL persistente. Não uses armazenamento temporário do servidor como base de dados.

COMO FUNCIONAM OS LINKS
-----------------------
Cada parceiro tem um slug próprio. O link leva ao Mukanda principal com o parâmetro ?parceiro=slug. O código atual do registo do Mukanda usa o campo "parceiro" para atribuição e mantém uma lista de slugs autorizados em MUKANDA_PARCEIROS. No painel do novo portal, copia a lista de parceiros autorizados e executa no Apps Script atual definirParceirosAprovados("slug1,slug2,...") sempre que aprovares novos parceiros. A atribuição definitiva de uma compra também depende de o Mukanda principal preservar o parâmetro até ao pedido de pagamento e validar a visita. Este portal também permite ao dono registar manualmente cada cliente confirmado na conta correta. O link, sozinho, não confirma pagamentos.

COMISSÕES E META
----------------
Cada cliente inserido pelo dono é considerado confirmado e gera 15% do valor registado. A meta de 20 clientes é acumulada entre meses; clientes e saldo não são apagados no fim do mês. O parceiro só pode pedir o levantamento quando tiver pelo menos 20 clientes confirmados e saldo disponível. O dono confirma o pagamento do levantamento no painel.

SEGURANÇA / LIMITES
------------------
- Parceiros entram com nome + código privado gerado pelo sistema. Isto evita que alguém se faça passar por outra pessoa escrevendo apenas o nome.
- O código do dono existe apenas no ambiente do servidor.
- O portal não lê automaticamente a base de dados interna do Mukanda principal. Já inclui a rota POST /api/pagamento-confirmado, protegida pelo cabeçalho Authorization: Bearer OWNER_CODE. Para automatizar, o código servidor do Mukanda (por exemplo, o Google Apps Script que já regista os pagamentos) deve chamar essa rota somente depois de marcar o pagamento como CONFIRMADO, enviando JSON com parceiro, nome_cliente, referencia e valor (inteiro em Kz). Não coloques OWNER_CODE no JavaScript público do Static Site. Até essa ligação servidor-a-servidor ser implementada e testada, o dono regista os clientes confirmados manualmente no painel.
- Se a base de dados for partilhada com outro sistema, não uses o mesmo schema sem verificar conflitos; o ideal é uma base PostgreSQL própria para este portal.

TESTE DE FUNCIONAMENTO
----------------------
1. Regista uma conta de teste na página inicial.
2. Aprova-a no painel do dono e copia o código apresentado uma única vez.
3. Sai da área do dono, entra como parceiro e confirma o painel.
4. No painel do dono, adiciona um cliente de teste com uma referência única e valor.
5. Confirma que a comissão aparece no painel do parceiro.
6. Testa a meta com clientes de teste antes de usar com parceiros reais.

IMPORTANTE
----------
O portal está preparado para a gestão e registo manual de clientes e comissões. Não afirmes aos parceiros que os clientes e pagamentos já sincronizam automaticamente com o Mukanda principal até essa integração de eventos estar implementada e testada.


CORRECAO DE ESTRUTURA DOS TEMPLATES
---------------------------------
Esta versao procura a pasta templates tanto na raiz do servico como dentro
de uma pasta mukanda_portal_parceiros. Ainda assim, a forma recomendada e
colocar app.py, requirements.txt, render.yaml, static/ e templates/ diretamente
na raiz do repositorio GitHub (nao dentro de uma pasta adicional).

No GitHub, confirme que existe: templates/home.html e templates/error.html.
Depois de substituir os ficheiros, faca um novo deploy no Render.
