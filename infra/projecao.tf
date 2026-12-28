# projeção dos clientes do OS Service, alimentada pela fila auth-clientes (ADR-011)
resource "aws_dynamodb_table" "clientes" {
  name         = "g52-clientes-auth-${var.environment}"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "documento"

  attribute {
    name = "documento"
    type = "S"
  }

  # só os removidos têm expiraEm
  ttl {
    attribute_name = "expiraEm"
    enabled        = true
  }
}

# a fila fica no g52-infra-sqs-tech-challenge; arn pelo nome para o destroy não depender dela
locals {
  fila_clientes_arn = "arn:aws:sqs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:g52-auth-clientes-${var.environment}"
}

data "aws_iam_policy_document" "projecao" {
  statement {
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem"]
    resources = [aws_dynamodb_table.clientes.arn]
  }
  statement {
    actions   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
    resources = [local.fila_clientes_arn]
  }
}

resource "aws_iam_role_policy" "projecao" {
  name   = "projecao-clientes"
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.projecao.json
}

resource "aws_lambda_event_source_mapping" "clientes" {
  event_source_arn        = local.fila_clientes_arn
  function_name           = aws_lambda_function.auth.arn
  batch_size              = 10
  function_response_types = ["ReportBatchItemFailures"]

  depends_on = [aws_iam_role_policy.projecao]
}
