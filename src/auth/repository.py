from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import cached_property

# já vem no runtime da lambda, por isso não está no requirements.txt
import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
# maior que a retenção da fila (4 dias) mais a da dlq (14)
_GUARDA_REMOVIDO = timedelta(days=30)


@dataclass(frozen=True)
class Cliente:
    id: int
    tipo_documento: str
    ativo: bool


class DatabaseUnavailable(Exception):
    pass


# projeção dos clientes do OS Service, uma linha por documento
class ClienteRepository:
    def __init__(self, table_name):
        self.table_name = table_name

    @cached_property
    def _table(self):
        config = Config(connect_timeout=1, read_timeout=2, retries={"total_max_attempts": 2})
        return boto3.resource("dynamodb", config=config).Table(self.table_name)

    def find_by_cpf(self, cpf):
        try:
            item = self._table.get_item(Key={"documento": cpf}).get("Item")
        except (BotoCoreError, ClientError) as exc:
            raise DatabaseUnavailable(str(exc)) from exc
        if item is None or item.get("removido"):
            return None
        return Cliente(int(item["clienteId"]), item["tipoDocumento"], item["ativo"])

    def salvar(self, documento, cliente, ocorrido_em):
        return self._gravar(documento, ocorrido_em, {
            "clienteId": cliente.id,
            "tipoDocumento": cliente.tipo_documento,
            "ativo": cliente.ativo,
        })

    # fica marcado em vez de apagar, senão uma atualização atrasada traz o cliente de volta
    def remover(self, documento, cliente_id, ocorrido_em):
        return self._gravar(documento, ocorrido_em, {
            "clienteId": cliente_id,
            "removido": True,
            "expiraEm": int((datetime.now(timezone.utc) + _GUARDA_REMOVIDO).timestamp()),
        })

    # a fila não garante ordem: evento mais antigo que o gravado é ignorado e devolve False
    def _gravar(self, documento, ocorrido_em, campos):
        micros = (ocorrido_em - _EPOCH) // timedelta(microseconds=1)
        try:
            self._table.put_item(
                Item={"documento": documento, "ocorridoEm": micros, **campos},
                ConditionExpression="attribute_not_exists(documento) OR ocorridoEm <= :novo",
                ExpressionAttributeValues={":novo": micros},
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
        return True
