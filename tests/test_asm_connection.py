from types import SimpleNamespace
from unittest.mock import Mock

import oracledb
import pytest

from bot.asm import GET_CARS, AsmClient, AsmConnection


def test_read_reconnects_once_when_oracle_closes_the_connection(monkeypatch):
    client = AsmClient(AsmConnection("unused", 1521, "unused", "unused"), "unused")
    closed = Mock()
    client._connection = closed
    broken = oracledb.DatabaseError(SimpleNamespace(full_code="DPY-4011"))
    read = Mock(side_effect=[broken, [{"CAR_ID": 1}]])
    monkeypatch.setattr(client, "_read", read)

    assert client._call(GET_CARS, [None]) == [{"CAR_ID": 1}]
    assert read.call_count == 2
    closed.close.assert_called_once()
    assert client._connection is None


def test_read_propagates_other_database_errors_without_retry(monkeypatch):
    client = AsmClient(AsmConnection("unused", 1521, "unused", "unused"), "unused")
    read = Mock(side_effect=oracledb.DatabaseError(SimpleNamespace(full_code="ORA-00942")))
    monkeypatch.setattr(client, "_read", read)

    with pytest.raises(oracledb.DatabaseError):
        client._call(GET_CARS, [None])
    read.assert_called_once()
