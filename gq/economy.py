# -*- coding: utf-8 -*-
"""全站积分流量聚合，与业务状态一起保存。"""
import time

from gq.store import today


def record(data, source, day=None, at=None, **values):
    """记录实际铸分、回收和本金变动；调用方持锁并负责保存。"""
    values = {key: value for key, value in values.items() if value}
    if not values:
        return
    ledger = data.setdefault('economyLedger', {'Version': 1, 'StartedAt': int(time.time() if at is None else at),
                                                'Coverage': 'Unverified', 'Days': {}})
    row = ledger['Days'].setdefault(today() if day is None else day, {}).setdefault(source, {})
    for key, value in values.items():
        row[key] = round(row.get(key, 0) + value, 2)
