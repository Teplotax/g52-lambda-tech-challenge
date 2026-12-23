# g52-lambda-tech-challenge

Function Serverless (AWS Lambda, Python 3.12) de **autenticação por CPF** do Tech Challenge, Grupo 52.

A função:

1. **Valida o CPF** informado (formato e dígitos verificadores);
2. **Consulta o cliente** na tabela `clientes` do PostgreSQL gerenciado: o cliente precisa existir e estar ativo (`ativo`, coluna criada na migration `V3` da app);
3. **Gera e devolve um JWT** (RS256) para consumo das APIs protegidas da aplicação principal.

Ela também emite o **token administrativo** da equipe da oficina (grant `client_credentials` do OAuth2). Os dois tokens são assinados pela mesma chave e se diferenciam pela claim `roles`:

| Token | Como obter | `roles` | O que acessa |
|---|---|---|---|
| Cliente | `POST /auth` com `{"cpf"}` | `["CLIENTE"]` | Consultar o próprio cadastro e os próprios veículos (`GET /clientes/documento/{documento}`, `GET /clientes/documento/{documento}/veiculos`) e as próprias OS, e aprovar o orçamento (`GET /ordensDeServico`, `GET /ordensDeServico/{id}`, `POST /ordensDeServico/{id}/aprovar`) |
| Administrativo | `POST /auth/token` com `client_credentials` | `["ADMIN"]` | Todas as rotas (cadastros, estoque, ciclo da OS) |

A chave pública de validação do token é publicada em formato **JWKS**. Assim, a aplicação Spring Boot valida os tokens sem compartilhar segredos.

O mesmo pacote também traz o **Lambda Authorizer** (`authorizer.lambda_handler`). É uma segunda função, do tipo TOKEN, que o API Gateway chama antes de encaminhar as rotas protegidas. Ela valida a assinatura, a expiração, o emissor e a audiência do JWT, e responde `401` quando o token for inválido. A policy devolvida libera só as rotas da role do token: um token de cliente numa rota administrativa recebe `403` do próprio Gateway. A aplicação repete essa checagem e ainda garante que o cliente só acesse as próprias OS.

## Links

| | |
|---|---|
| Documentação da API (Swagger) | https://teplotax.github.io/doc-api-g52-tech-challenge-v1/ |
| Collection Postman/Insomnia | Enviada no PDF de entrega, porque contém CPFs de teste do seed |
| Arquitetura da solução (diagramas, RFCs, ADRs) | [`g52-app-tech-challenge/docs/arquitetura`](https://github.com/Teplotax/g52-app-tech-challenge/tree/main/docs/arquitetura) |
| Pipelines | [GitHub Actions](https://github.com/Teplotax/g52-lambda-tech-challenge/actions) |

### Deploys

Todos os ambientes respondem pelo mesmo API Gateway, com um stage por ambiente:

| Ambiente | URL base | Healthcheck |
|---|---|---|
| dev | https://08onkvn4jb.execute-api.us-east-1.amazonaws.com/dev | [`/dev/health`](https://08onkvn4jb.execute-api.us-east-1.amazonaws.com/dev/health) |
| hom | https://08onkvn4jb.execute-api.us-east-1.amazonaws.com/hom | [`/hom/health`](https://08onkvn4jb.execute-api.us-east-1.amazonaws.com/hom/health) |
| prod | https://08onkvn4jb.execute-api.us-east-1.amazonaws.com/prod | [`/prod/health`](https://08onkvn4jb.execute-api.us-east-1.amazonaws.com/prod/health) |

Para economizar, os ambientes ficam desligados quando não estão em uso ([ADR-003](https://github.com/Teplotax/g52-app-tech-challenge/blob/main/docs/arquitetura/adrs/ADR-003-ambientes.md)). O healthcheck mostra se um ambiente está no ar.

## Arquitetura

```mermaid
sequenceDiagram
    autonumber
    actor C as Cliente
    participant GW as API Gateway
    participant L as Lambda g52-lambda-auth
    participant DB as RDS PostgreSQL
    participant APP as App (EKS)

    C->>GW: POST /auth {"cpf": "..."}
    GW->>L: AWS_PROXY
    L->>L: valida CPF
    L->>DB: SELECT ... FROM clientes WHERE documento = :cpf
    DB-->>L: cliente
    L-->>GW: 200 {access_token, token_type, expires_in}
    GW-->>C: JWT

    participant AZ as Lambda Authorizer
    C->>GW: GET /ordensDeServico (Authorization: Bearer JWT)
    GW->>AZ: valida JWT (resultado em cache por 5 min)
    AZ-->>GW: policy Allow (ou 401)
    GW->>APP: encaminha
    APP->>GW: GET /.well-known/jwks.json (cacheado)
    APP-->>C: resposta da API protegida
```

```mermaid
flowchart LR
    gw["API Gateway"] -- invoke --> fn["Lambda (python3.12)"]
    subgraph vpc["VPC (subnets do RDS)<br/>SG lambda + SG g52-rds-tech-challenge-{env}-clients"]
        fn -- "5432/TLS" --> rds[("RDS PostgreSQL")]
    end
    fn --> logs["CloudWatch Logs<br/>(JSON estruturado)"]
```

A função roda na VPC do RDS para alcançar o banco privado. Essas subnets não têm NAT, então a função não consegue chamar o Secrets Manager em runtime. Por isso a chave privada do JWT e as credenciais do banco chegam por variável de ambiente, que a Lambda guarda criptografada em repouso com KMS. O Terraform lê as credenciais do secret `g52-rds-tech-challenge-<ambiente>/credentials` no deploy. Decisão registrada no [ADR-004](https://github.com/Teplotax/g52-app-tech-challenge/blob/main/docs/arquitetura/adrs/ADR-004-segredos-da-lambda.md).

## Contrato

### `POST /auth`

```json
{ "cpf": "555.632.710-64" }
```

| Status | Quando | Corpo |
|---|---|---|
| `200` | Cliente encontrado e habilitado | `{"access_token": "<jwt>", "token_type": "Bearer", "expires_in": 3600}` |
| `400` | Corpo inválido ou CPF inválido | `{"message": "CPF inválido", "exceptionType": "BadRequest"}` |
| `401` | CPF não cadastrado | `{"message": "Cliente não encontrado", "exceptionType": "Unauthorized"}` |
| `403` | Cliente inativo (`clientes.ativo = false`) ou não habilitado para autenticar por CPF (`tipo_documento` diferente de `CPF`) | `{"message": "...", "exceptionType": "Forbidden"}` |
| `503` | Banco indisponível ou não configurado | `{"message": "...", "exceptionType": "ServiceUnavailable"}` |

Os erros seguem o `ErrorMessage` do contrato da API (`g52-api-tech-challenge-v1-ext`).

Claims do token:

| Claim | Valor |
|---|---|
| `sub` | id do cliente |
| `cpf` | CPF (somente dígitos) |
| `name` | nome social (ou nome) |
| `email` | e-mail do cliente |
| `roles` | `["CLIENTE"]` |
| `iss` / `aud` | `g52-lambda-auth` / `tech-challenge-api` (configuráveis) |
| `iat` / `nbf` / `exp` | emissão e expiração (padrão: 1h) |

O header do token traz o `kid` (thumbprint RFC 7638 da chave pública).

### `POST /auth/token`

Grant `client_credentials` (RFC 6749). As credenciais vão no corpo (`application/x-www-form-urlencoded` ou JSON) ou no header `Authorization: Basic base64(client_id:client_secret)`:

```
grant_type=client_credentials&client_id=g52-oficina-admin&client_secret=<secret>
```

| Status | Quando |
|---|---|
| `200` | `{"access_token": "<jwt>", "token_type": "Bearer", "expires_in": 3600}`, com `sub` = `client_id` e `roles: ["ADMIN"]` |
| `400` | `grant_type` diferente de `client_credentials` |
| `401` | `client_id` ou `client_secret` inválido |

O `client_secret` é gerado pelo Terraform e fica no secret `g52-lambda-auth-<ambiente>/admin-client`. A função recebe só o hash SHA-256 dele por variável de ambiente e compara em tempo constante:

```bash
aws secretsmanager get-secret-value --secret-id g52-lambda-auth-dev/admin-client --query SecretString --output text
```

### `GET /.well-known/jwks.json`

Retorna a chave pública RS256 (`{"keys": [{"kty": "RSA", "kid": "...", "n": "...", "e": "AQAB", ...}]}`).

### Correlation ID

Se o header `x-correlationid` vier na requisição, ele é propagado. Caso contrário, a função gera um. O valor volta no header de resposta e aparece em todos os logs, que são JSON estruturado com o CPF mascarado.

## Tecnologias

- Python 3.12 (AWS Lambda), `pg8000` (driver PostgreSQL puro Python), `PyJWT` + `cryptography`
- AWS Lambda, RDS PostgreSQL, CloudWatch Logs, IAM, VPC
- Terraform (state no S3 `g52-terraform-state-dev-<account>`)
- GitHub Actions com OIDC (role `github-actions-terraform-dev`)

## Estrutura

```
src/
  handler.py          # entrypoint (handler.lambda_handler) e roteamento
  authorizer.py       # Lambda Authorizer (authorizer.lambda_handler)
  auth/
    cpf.py            # validação de CPF
    service.py        # regras de autenticação
    repository.py     # consulta de clientes no PostgreSQL
    tokens.py         # JWT RS256 + JWKS
    logger.py         # logs JSON
    http.py           # utilitários de evento/resposta do API Gateway
    config.py         # variáveis de ambiente
tests/                # pytest
scripts/build.sh      # gera ./build (código + dependências linux x86_64)
infra/                # Terraform
```

## Execução local

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest -v
```

Para gerar o pacote da Lambda (o mesmo usado pelo pipeline), rode `sh scripts/build.sh`.

## Infraestrutura (Terraform)

| Recurso | Descrição |
|---|---|
| `aws_lambda_function.auth` | Função `python3.12`, handler `handler.lambda_handler` |
| `tls_private_key.jwt` | Chave RSA 2048 de assinatura do JWT (fica só no state do Terraform e na env da função) |
| `data.aws_db_instance` / `data.aws_secretsmanager_secret_version` / `data.aws_db_subnet_group` | Endpoint, credenciais e subnets do RDS (repositório `g52-infra-rds-tech-challenge`) |
| `aws_iam_role.lambda` | Execução básica e acesso à VPC |
| `aws_cloudwatch_log_group.lambda` | Logs com retenção configurável |
| `aws_security_group.lambda` | SG da função (saída liberada). A função também anexa o SG `g52-rds-tech-challenge-<ambiente>-clients`, o único aceito pelo RDS |
| `aws_lambda_permission.api_gateway` | Permite que o API Gateway invoque a função |
| `aws_lambda_function.authorizer` | `g52-lambda-auth-<ambiente>-authorizer`, handler `authorizer.lambda_handler`, recebe a chave pública por variável de ambiente (sem acesso a segredos ou ao banco, fora da VPC) |
| `aws_iam_role.authorizer` | Somente execução básica (logs) |
| `random_password.admin_client_secret` + `aws_secretsmanager_secret.admin_client` | Credencial `client_credentials` do token administrativo |

### Variáveis (`infra/inventories/dev/terraform.tfvars`)

| Variável | Descrição |
|---|---|
| `function_name` | Nome da função; também compõe a key do state |
| `db_identifier` | Identificador do RDS. A partir dele o Terraform encontra o endpoint, o secret `<id>/credentials`, as subnets e o SG `<id>-clients` |
| `db_ssl` | Conexão TLS verificada com o CA bundle do RDS (incluído no pacote pelo build) |
| `jwt_issuer`, `jwt_audience`, `jwt_ttl_seconds` | Parâmetros do token |
| `admin_client_id` | `client_id` do token administrativo (padrão `g52-oficina-admin`) |
| `destroy` | `true` faz o pipeline executar `terraform destroy` |

O RDS precisa existir antes do deploy desta função, porque o `terraform plan` lê os dados dele.

### Outputs

| Output | Uso |
|---|---|
| `invoke_arn` | Integração `AWS_PROXY` no API Gateway (`POST /auth`, `POST /auth/token`, `GET /.well-known/jwks.json`) |
| `admin_client_secret_name` | Secret com o `client_id`/`client_secret` do token administrativo |
| `function_name` / `function_arn` | Referência da função |
| `security_group_id` | SG da função |
| `authorizer_function_name` / `authorizer_invoke_arn` | Authorizer referenciado no `securitySchemes` do contrato OpenAPI |

## Deploy (CI/CD)

```
feature/** -> develop -> release/vX.X.X -> main
```

| Workflow | Gatilho | Ação |
|---|---|---|
| `1 - [FEAT] Build & PR` | Push em `feature/**` | Abre PR automático para `develop` |
| `2 - [DEV] Build and Deploy` | Merge em `develop` | Deploy em **dev**: testes (pytest), build do pacote, `terraform apply` (ou `destroy`) e smoke test do JWKS; cria a branch e o PR `release/vX.X.X` |
| `3 - [HOM] Deploy & Promote` | Merge do PR em `release/**` | Deploy em **hom** e abre o PR da release para `main` |
| `5 - [PROD] Deploy` | Merge em `main` | Deploy em **prod** |
| `Deploy manual` | Manual | Deploy ou destroy de um ambiente, sem depender do `destroy` do tfvars |
| `Deploy` (`deploy.yml`) | Chamado pelos anteriores | Deploy reutilizável, parametrizado por ambiente |

A autenticação com a AWS é feita via **OIDC** com o role `github-actions-terraform-dev`.

### Ambientes

| Ambiente | Branch | Quando sobe | `destroy` padrão | Configuração |
|---|---|---|---|---|
| **dev** | `develop` | Push em `develop` | `true` (sobe só quando precisa) | `infra/inventories/dev` (`g52-lambda-auth-dev`, banco `g52-rds-tech-challenge-dev`) |
| **hom** | `release/*` | Merge do PR `develop` para `release/*` | `false` (fica no ar) | `infra/inventories/hom` (`g52-lambda-auth-hom`, banco `g52-rds-tech-challenge-hom`) |
| **prod** | `main` | Merge do PR `release/*` para `main` | `true` (ligado só para demonstração) | `infra/inventories/prod` (`g52-lambda-auth-prod`, banco `g52-rds-tech-challenge-prod`) |

O deploy fica no workflow reutilizável `deploy.yml`, chamado pelos três gatilhos com o ambiente como parâmetro. Cada ambiente usa o ambiente de mesmo nome no GitHub (`Settings -> Environments`), com a variável `AWS_ACCOUNT_ID`. O state do Terraform fica no bucket `g52-terraform-state-dev-<account>`, na chave `<ambiente>/...`.

A branch `main` é protegida: não aceita push direto, e o merge só acontece por Pull Request.

Cada ambiente tem sua própria chave de assinatura e seu próprio `client_secret` administrativo (`g52-lambda-auth-<ambiente>/admin-client`). Um token de um ambiente não vale nos outros.

## Testando o deploy

Pelo API Gateway (o CPF é de um cliente do seed):

```bash
curl -s -X POST https://08onkvn4jb.execute-api.us-east-1.amazonaws.com/dev/auth \
  -H "Content-Type: application/json" -d '{"cpf": "555.632.710-64"}'
```

Direto na função, sem passar pelo Gateway:

```bash
aws lambda invoke --function-name g52-lambda-auth-dev \
  --cli-binary-format raw-in-base64-out \
  --payload '{"httpMethod":"POST","path":"/auth","headers":{},"body":"{\"cpf\":\"55563271064\"}"}' \
  response.json && cat response.json
```

## Repositórios do projeto

| Repositório | Conteúdo |
|---|---|
| [g52-app-tech-challenge](https://github.com/Teplotax/g52-app-tech-challenge) | Aplicação Spring Boot, manifestos Kubernetes e documentação de arquitetura |
| **g52-lambda-tech-challenge** (este) | Function Serverless de autenticação (CPF e `client_credentials`) e Lambda Authorizer |
| [g52-infra-eks-tech-challenge](https://github.com/Teplotax/g52-infra-eks-tech-challenge) | Cluster EKS, ECR, add-ons e observabilidade (New Relic) |
| [g52-infra-rds-tech-challenge](https://github.com/Teplotax/g52-infra-rds-tech-challenge) | Banco gerenciado (RDS PostgreSQL) e modelo de dados |
| [g52-infra-gateway-tech-challenge](https://github.com/Teplotax/g52-infra-gateway-tech-challenge) | REST API do API Gateway e roles da conta |
| [g52-api-tech-challenge-v1-ext](https://github.com/Teplotax/g52-api-tech-challenge-v1-ext) | Contrato OpenAPI importado no API Gateway (stages dev/hom/prod) |
| [doc-api-g52-tech-challenge-v1](https://github.com/Teplotax/doc-api-g52-tech-challenge-v1) | Swagger publicado no GitHub Pages |
