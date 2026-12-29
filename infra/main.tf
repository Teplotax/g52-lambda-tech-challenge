data "aws_caller_identity" "current" {}

# chave do jwt, vai pra lambda por env (só fica no state)
resource "tls_private_key" "jwt" {
  algorithm = "RSA"
  rsa_bits  = 2048
}

# credencial client_credentials da equipe (token ADMIN)
# o secret é pra equipe pegar, a lambda só recebe o hash
resource "random_password" "admin_client_secret" {
  length  = 40
  special = false
}

resource "aws_secretsmanager_secret" "admin_client" {
  name                    = "${var.function_name}/admin-client"
  description             = "client_id/client_secret do token administrativo (client_credentials)"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "admin_client" {
  secret_id = aws_secretsmanager_secret.admin_client.id
  secret_string = jsonencode({
    client_id     = var.admin_client_id
    client_secret = random_password.admin_client_secret.result
  })
}

data "aws_iam_policy_document" "assume_role" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lambda" {
  name               = "${var.function_name}-role"
  assume_role_policy = data.aws_iam_policy_document.assume_role.json
}

resource "aws_iam_role_policy_attachment" "basic_execution" {
  role       = aws_iam_role.lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

# ../build é gerado pelo scripts/build.sh
data "archive_file" "lambda" {
  type        = "zip"
  source_dir  = "${path.module}/../build"
  output_path = "${path.module}/../dist/lambda.zip"
}

resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${var.function_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "auth" {
  function_name    = var.function_name
  description      = "Autenticacao por CPF: valida o CPF, consulta o cliente e emite JWT"
  role             = aws_iam_role.lambda.arn
  runtime          = "python3.12"
  architectures    = ["x86_64"]
  handler          = "handler.lambda_handler"
  memory_size      = var.memory_size
  timeout          = var.timeout
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256

  # segredos por env, ver ADR-004
  environment {
    variables = {
      SERVICE_NAME               = var.function_name
      CLIENTES_TABLE             = aws_dynamodb_table.clientes.name
      JWT_PRIVATE_KEY_PEM        = tls_private_key.jwt.private_key_pem
      ADMIN_CLIENT_ID            = var.admin_client_id
      ADMIN_CLIENT_SECRET_SHA256 = sha256(random_password.admin_client_secret.result)
      JWT_ISSUER                 = var.jwt_issuer
      JWT_AUDIENCE               = var.jwt_audience
      JWT_TTL_SECONDS            = tostring(var.jwt_ttl_seconds)
    }
  }

  tags = local.function_tags

  depends_on = [
    aws_cloudwatch_log_group.lambda,
    aws_iam_role_policy_attachment.basic_execution,
  ]
}

# integração fica no repo do gateway
resource "aws_lambda_permission" "api_gateway" {
  statement_id  = "AllowAPIGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.auth.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "arn:aws:execute-api:${var.aws_region}:${data.aws_caller_identity.current.account_id}:*/*/*"
}

# authorizer, mesmo zip, só precisa da chave pública
resource "aws_iam_role" "authorizer" {
  name               = "${local.authorizer_name}-role"
  assume_role_policy = data.aws_iam_policy_document.assume_role.json
}

resource "aws_iam_role_policy_attachment" "authorizer_basic_execution" {
  role       = aws_iam_role.authorizer.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_cloudwatch_log_group" "authorizer" {
  name              = "/aws/lambda/${local.authorizer_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "authorizer" {
  function_name    = local.authorizer_name
  description      = "Lambda Authorizer: valida o JWT emitido pela ${var.function_name}"
  role             = aws_iam_role.authorizer.arn
  runtime          = "python3.12"
  architectures    = ["x86_64"]
  handler          = "authorizer.lambda_handler"
  memory_size      = 128
  timeout          = 5
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256

  environment {
    variables = {
      SERVICE_NAME       = local.authorizer_name
      JWT_PUBLIC_KEY_PEM = tls_private_key.jwt.public_key_pem
      JWT_ISSUER         = var.jwt_issuer
      JWT_AUDIENCE       = var.jwt_audience
    }
  }

  tags = merge(local.function_tags, { service = local.authorizer_name })

  depends_on = [
    aws_cloudwatch_log_group.authorizer,
    aws_iam_role_policy_attachment.authorizer_basic_execution,
  ]
}

resource "aws_lambda_permission" "authorizer_api_gateway" {
  statement_id  = "AllowAPIGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.authorizer.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "arn:aws:execute-api:${var.aws_region}:${data.aws_caller_identity.current.account_id}:*/*"
}
