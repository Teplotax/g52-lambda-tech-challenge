import json

import boto3
import pytest
from moto import mock_aws

from auth.logger import JsonLogger
from auth.repository import Cliente, ClienteRepository, DatabaseUnavailable
from auth.service import AuthService
from handler import lambda_handler

CPF = "55563271064"
TABELA = "g52-clientes-auth-test"


@pytest.fixture
def repository(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName=TABELA, BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "documento", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "documento", "AttributeType": "S"}])
        yield ClienteRepository(TABELA)


@pytest.fixture
def service(settings, signing_key, repository):
    return AuthService(settings, repository, lambda: signing_key, JsonLogger)


def record(tipo, quando, message_id="m1", documento=CPF, **payload):
    dados = {"clienteId": 1, "documento": documento, **payload}
    if tipo == "ClienteAtualizado":
        dados = {"tipoDocumento": "CPF", "ativo": True, **dados}
    corpo = {"messageId": "x", "type": tipo, "occurredAt": quando, "producer": "os-service", "payload": dados}
    return {"messageId": message_id, "eventSource": "aws:sqs", "body": json.dumps(corpo)}


def enviar(service, *records):
    return lambda_handler({"Records": list(records)}, None, service=service)["batchItemFailures"]


def test_cliente_da_fila_consegue_logar(service, repository):
    assert enviar(service, record("ClienteAtualizado", "2026-12-05T00:00:00Z")) == []
    assert repository.find_by_cpf(CPF) == Cliente(1, "CPF", True)

    event = {"httpMethod": "POST", "path": "/auth", "headers": {}, "body": json.dumps({"cpf": CPF})}
    assert lambda_handler(event, None, service=service)["statusCode"] == 200


def test_cliente_desconhecido(repository):
    assert repository.find_by_cpf(CPF) is None


def test_desativar_cliente(service, repository):
    enviar(service, record("ClienteAtualizado", "2026-12-05T00:00:00Z"),
           record("ClienteAtualizado", "2026-12-05T00:00:01Z", ativo=False))
    assert repository.find_by_cpf(CPF).ativo is False


# sem fração e com fração: como texto, "00Z" ficaria depois de "00.5Z"
def test_evento_antigo_nao_sobrescreve(service, repository):
    falhas = enviar(service, record("ClienteAtualizado", "2026-12-05T00:00:00.500Z", ativo=False),
                    record("ClienteAtualizado", "2026-12-05T00:00:00Z", ativo=True))
    assert falhas == []
    assert repository.find_by_cpf(CPF).ativo is False


def test_mensagem_repetida_nao_muda_nada(service, repository):
    msg = record("ClienteAtualizado", "2026-12-05T00:00:00.123456789Z")
    assert enviar(service, msg, msg) == []
    assert repository.find_by_cpf(CPF) == Cliente(1, "CPF", True)


def test_remocao_vale_mesmo_com_atualizacao_atrasada(service, repository):
    enviar(service, record("ClienteRemovido", "2026-12-05T00:00:02Z"),
           record("ClienteAtualizado", "2026-12-05T00:00:01Z"))
    assert repository.find_by_cpf(CPF) is None


def test_documento_cadastrado_de_novo_depois_da_remocao(service, repository):
    enviar(service, record("ClienteRemovido", "2026-12-05T00:00:02Z"),
           record("ClienteAtualizado", "2026-12-05T00:00:03Z", clienteId=9))
    assert repository.find_by_cpf(CPF) == Cliente(9, "CPF", True)
    assert "expiraEm" not in repository._table.get_item(Key={"documento": CPF})["Item"]


def test_so_a_mensagem_com_erro_volta_para_a_fila(service, repository):
    falhas = enviar(service, {"messageId": "ruim", "body": "nao-e-json"},
                    record("Outro", "2026-12-05T00:00:00Z", message_id="tipo"),
                    record("ClienteAtualizado", "2026-12-05T00:00:00Z", message_id="boa"))
    assert falhas == [{"itemIdentifier": "ruim"}, {"itemIdentifier": "tipo"}]
    assert repository.find_by_cpf(CPF) is not None


def test_tabela_fora_do_ar(repository):
    repository.table_name = "nao-existe"
    with pytest.raises(DatabaseUnavailable):
        repository.find_by_cpf(CPF)


def test_falha_ao_gravar_devolve_a_mensagem(service, repository):
    repository.table_name = "nao-existe"
    assert enviar(service, record("ClienteAtualizado", "2026-12-05T00:00:00Z")) == [{"itemIdentifier": "m1"}]


def test_log_nao_mostra_o_documento(service, capsys):
    enviar(service, record("ClienteAtualizado", "2026-12-05T00:00:00Z"))
    saida = capsys.readouterr().out
    assert "projecao.atualizada" in saida
    assert CPF not in saida
