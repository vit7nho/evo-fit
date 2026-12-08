# Segurança, privacidade e LGPD

> Este documento registra decisões técnicas. **Não substitui revisão jurídica.** Os itens marcados com ⚖ exigem revisão por profissional de privacidade/jurídico antes de um lançamento real.

## 1. Classificação dos dados

| Classe | Exemplos | Tratamento |
|---|---|---|
| Identificação | e-mail, nome de exibição | Acesso só do próprio usuário; e-mail nunca enviado à IA. |
| Credenciais | hash da senha, refresh tokens | Argon2id / SHA-256; nunca em logs nem respostas. |
| **Dados sensíveis de saúde** (LGPD art. 5º II, art. 11) | limitações físicas, sintomas, peso, medidas, FC, registros alimentares | Consentimento específico e destacado; minimização; enviados à IA somente quando a pergunta exigir e o consentimento de IA estiver ativo. |
| Dados de atividade | treinos, séries, corridas | Acesso só do próprio usuário. |
| Conteúdo de conversa com a IA | mensagens | Retenção limitada (ver §5); excluível pelo usuário. |

## 2. Controles técnicos

- **Autorização por usuário em todas as consultas:** repositórios recebem `user_id` do token; não existe repositório “sem dono” para dados pessoais. Testes automatizados para cada endpoint garantem que o usuário B recebe `404` ao acessar um recurso do usuário A. **(2.10)** Implementado em `services/api/tests/test_authorization.py` (ADR-038): matriz com todas as operações protegidas, credenciais inválidas, ids misturados e ids alheios no corpo; um teste compara a lista com o OpenAPI, então endpoint novo sem classificação quebra a suíte.
- **IDs do cliente nunca determinam a propriedade:** o `user_id` nunca vem do corpo da requisição. IDs de entidades relacionadas (ex.: `exercise_id` em uma ficha) são validados quanto à visibilidade (catálogo global ou criado pelo próprio usuário). **(2.4)** A biblioteca já aplica essa regra: exercício próprio de outra pessoa responde 404 e o catálogo é só leitura (403).
- **Validação de entrada:** Pydantic com limites (tamanhos de texto, faixas numéricas plausíveis, ex.: carga 0–1000 kg, repetições 0–200).
- **Senhas:** Argon2id (parâmetros padrão do argon2-cffi, RFC 9106); 10 a 128 caracteres, sem senhas comuns nem o próprio e-mail. E-mail inexistente e senha errada têm a mesma resposta e o mesmo tempo (verificação descartável). ✅ 2.1
- **Limite de tentativas** ✅ 2.1 (em memória, por processo — ADR-022): login 20/5 min por IP e 5 falhas/15 min por e-mail (bloqueia até com a senha certa); cadastro 5/h por IP; refresh 60/5 min por IP. Resposta `429` com `Retry-After`.
- **Sessão:** access token JWT HS256 de 15 min (algoritmo fixo, `iss` e `typ` verificados); refresh opaco de 256 bits, 30 dias, guardado só como SHA-256, com rotação e detecção de reutilização; logout revoga a família de tokens. ✅ 2.1
- **App:** refresh token no Android Keystore (`flutter_secure_storage`); access token só em memória; backup automático do Android desligado para o token não ir a outro aparelho. ✅ 2.1
- **Segredos:** apenas em variáveis de ambiente; `.env` no `.gitignore`; `.env.example` sem valores reais. O app e o site não recebem nenhuma chave de IA.
- **Logs:** JSON estruturado com uma lista de campos removidos (senha e hash, tokens, `authorization`, chaves e segredos, notas, o texto livre das limitações e o conteúdo das mensagens; lista em `app/core/logging.py`). Os metadados de chamadas à IA registram tokens, latência e ferramentas usadas — **não** o conteúdo.
- **Erros:** respostas sem *stack trace* fora de `development`.
- **Métricas (ADR-071):** `GET /metrics` publica só contagens e tempos agregados por rota (o modelo da rota, como `/api/v1/goals/{goal_id}`, nunca o caminho com ids), status e ferramenta da IA; nenhum id, e-mail, corpo ou texto de mensagem vira rótulo, e nomes de ferramenta inventados pelo modelo viram `desconhecida`. Prometheus e Grafana ouvem só em `127.0.0.1`. Fora da máquina local, `METRICS_TOKEN` faz a rota exigir `Authorization: Bearer`.
- **CORS:** só as origens configuradas (site e dev). O app mobile não depende de CORS.
- **HTTPS** obrigatório fora do ambiente local: o APK de release só aceita HTTPS, a não ser na variante de demonstração local gerada com `-AllowHttp` (ADR-067). A hospedagem não foi feita.
- **Criptografia em repouso:** na v1, depende do disco/volume do provedor. Os tokens de integrações externas (futuras) serão criptografados na aplicação (Fernet/AES-GCM, chave em variável de ambiente).

## 3. Consentimentos

**Implementado (2.2):** `health_data` e `ai_processing` são concedidos e revogados pelo usuário (`PUT`/`DELETE /me/consents/{kind}`); `terms_privacy` só no cadastro. Dados de saúde (`limitation_tags`, `limitations_note`) são recusados sem `health_data` ativo, e **revogar `health_data` apaga esses dados** (ADR-026). O app pede o consentimento em um cartão próprio, destacado, antes de mostrar os campos de saúde. **(2.3)** Metas de peso (`weight_loss`, `weight_gain`, `weight_maintenance`) também exigem `health_data` e são apagadas na revogação; o formulário da meta pede a autorização antes de enviar. **(3.2)** A frequência cardíaca das atividades também exige `health_data` e é apagada na revogação (o resto da atividade fica); o formulário da atividade pede a autorização no próprio cartão. A confirmação de revogação no perfil passou a listar tudo o que é apagado (limitações, metas de peso e FC) e o texto do consentimento cita peso e frequência cardíaca. **(3.3)** Os planos usam as limitações só no momento da geração e só com `health_data` ativo (semanas repetidas para joelho, quadril, tornozelo ou lombar; aviso médico para condição cardíaca ou pressão alta); o plano guarda apenas indicadores (`joint_care`, `medical_clearance_advised`), nunca as limitações, e eles saem do plano na revogação (as sessões continuam: são a prescrição de treino). Os logs do plano levam só ids e o tipo. A confirmação de revogação avisa que os planos continuam sem a menção à limitação.

Registrados em `user_consents` (tipo, versão do texto, data, revogação):

- `terms_privacy` — obrigatório no cadastro. ⚖ Os textos de Termos e Política de Privacidade precisam ser redigidos/revisados.
- `health_data` — necessário para registrar limitações, peso, medidas e nutrição. Sem ele, esses campos ficam desativados no app.
- `ai_processing` — necessário para usar a IA (**4.3:** sem ele, enviar uma pergunta dá 403 e nada vai ao provedor; revogar bloqueia as próximas). Explica que os dados pertinentes à pergunta são enviados a um provedor externo (nomeado) e quais categorias são enviadas. ⚖ Há transferência internacional de dados (LGPD art. 33) — verificar o enquadramento legal.

## 4. Direitos do titular

- **Acesso/portabilidade:** `GET /api/v1/me/export` (JSON com todos os dados do usuário). ✅ 5.6 (ADR-063): tabela por tabela, de uma lista conferida por teste contra o banco; sem o hash da senha e os tokens; até 10 por hora; no app, salvo pelo “Salvar como” do Android.
- **Exclusão de conta:** `DELETE /api/v1/me` com reautenticação → exclusão física em cascata dos dados pessoais; logs técnicos mantêm só IDs pseudônimos até expirarem. ✅ 5.6 (ADR-063): a senha é conferida com o mesmo limite de erros do login; no app, uma tela com a lista do que some, a senha e uma confirmação explícita.
- **Correção:** edição normal pelos endpoints de cada módulo.
- **Revogação de consentimento:** revogar `ai_processing` bloqueia novas chamadas; revogar `health_data` apaga na hora os dados de saúde (o app avisa antes o que será apagado). **(5.1)** Refeições exigem `health_data` e são apagadas na revogação; os alimentos próprios (valores de embalagem) não são dado de saúde e ficam. Os logs das refeições levam só os ids. **(5.2)** **(5.3)** Peso e medidas exigem `health_data`, são apagados na revogação e os logs levam só os ids. As metas nutricionais também exigem `health_data` e são apagadas na revogação; metas fora dos limites de segurança (ADR-059 — calorias muito baixas ou altas, macronutrientes extremos, calorias para menores de 18 anos) são recusadas com a orientação de procurar um nutricionista ou médico.

## 5. Retenção (proposta, não automatizada)

| Dado | Retenção |
|---|---|
| Conta e registros | Enquanto a conta existir |
| Conversas com a IA | 180 dias (configurável) ou até a exclusão pelo usuário |
| Metadados de execução da IA | 90 dias |
| Logs de aplicação | 30 dias |
| Refresh tokens revogados/expirados | Removidos por limpeza periódica após 7 dias |

⚖ Os prazos devem ser validados juridicamente. Nenhuma rotina de limpeza foi implementada: hoje os dados ficam até a exclusão pela pessoa (ou da conta). Só as propostas da IA vencem sozinhas, em 7 dias. Ver [LIMITACOES](LIMITACOES.md).

## 6. Pendências antes de um lançamento real ⚖

1. Termos de Uso e Política de Privacidade.
2. Base legal e contrato (DPA) com o provedor de IA; transferência internacional. **(4.4, ADR-056)** O provedor é o Google (Gemini API). No plano gratuito o Google pode usar o conteúdo enviado para melhorar os produtos dele e revisores humanos podem lê-lo: serve para a demonstração do TCC, com contas e dados de demonstração. Com `AI_FREE_TIER=true` o texto livre das limitações nunca é enviado (só as etiquetas) e o consentimento no app nomeia o Google, os servidores fora do Brasil e esse uso. Para uso real: plano pago (o conteúdo não é usado para melhorar os produtos) e a revisão do DPA. **(ADR-057)** O provedor principal passa a ser o Groq: pelo contrato de serviços, ele não usa as entradas e saídas para treinar modelos e, por padrão, não guarda os dados das requisições (registros por até 30 dias só para investigar abuso; dá para desligar e há retenção zero); dados guardados ficam nos EUA. O Gemini fica de reserva, e o consentimento nomeia as duas empresas, com o aviso do uso do conteúdo só para o Google. Os erros de validação da configuração não mostram mais o valor recebido (`hide_input_in_errors`): uma chave posta na variável errada não vai para o terminal nem para os logs; os testes não carregam as chaves do `.env`. **(ADR-058)** O modo demonstração (`AI_PROVIDER=demo`, ou no fim da lista) responde por regras no próprio servidor: nada é enviado a empresas de IA, e o consentimento e a resposta dizem isso.
3. Encarregado (DPO) e canal do titular.
4. Avaliação de impacto (RIPD) por envolver dados de saúde.
5. Teste de intrusão/revisão de segurança independente.
6. Plano de resposta a incidentes (comunicação à ANPD).
7. Revisão do conteúdo de exercícios e das orientações da IA por profissionais de Educação Física e Nutrição.
