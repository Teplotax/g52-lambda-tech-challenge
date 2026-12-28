environment   = "prod"
function_name = "g52-lambda-auth-prod"
aws_region    = "us-east-1"
destroy       = true

# jwt
jwt_issuer      = "g52-lambda-auth"
jwt_audience    = "tech-challenge-api"
jwt_ttl_seconds = 3600

log_retention_days = 7
