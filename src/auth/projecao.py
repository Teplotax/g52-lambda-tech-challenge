# eventos da fila auth-clientes, formato em docs/arquitetura/mensagens.md do g52-app-tech-challenge
import json
from datetime import datetime

from .cpf import mask_documento
from .repository import Cliente


class ProjecaoClientes:
    def __init__(self, repository, logger_factory):
        self.repository = repository
        self.logger_factory = logger_factory

    # só as que falharam voltam para a fila; depois de 5 tentativas vão para a dlq
    def processar(self, records):
        falhas = []
        for record in records:
            log = self.logger_factory(sqsMessageId=record["messageId"])
            try:
                self._aplicar(json.loads(record["body"]), log)
            except Exception as exc:
                log.error("Falha ao atualizar a projeção", event="projecao.falha", error=str(exc),
                          errorType=type(exc).__name__)
                falhas.append({"itemIdentifier": record["messageId"]})
        return {"batchItemFailures": falhas}

    def _aplicar(self, mensagem, log):
        tipo, dados = mensagem["type"], mensagem["payload"]
        documento, cliente_id = dados["documento"], dados["clienteId"]
        ocorrido_em = datetime.fromisoformat(mensagem["occurredAt"])

        if tipo == "ClienteAtualizado":
            cliente = Cliente(cliente_id, dados["tipoDocumento"], dados["ativo"])
            gravou = self.repository.salvar(documento, cliente, ocorrido_em)
        elif tipo == "ClienteRemovido":
            gravou = self.repository.remover(documento, cliente_id, ocorrido_em)
        else:
            raise ValueError(f"tipo desconhecido: {tipo}")

        log.info("Projeção atualizada" if gravou else "Evento antigo ignorado",
                 event="projecao.atualizada" if gravou else "projecao.ignorada", tipo=tipo, clienteId=cliente_id,
                 documento=mask_documento(documento), correlationId=mensagem.get("correlationId"))
