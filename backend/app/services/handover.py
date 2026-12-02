"""分段交接凭证领域服务：衔接分段运输任务与整票签收。

每个承运段只留一张生效凭证：承运人领取回执后确认接货；改派时作废旧回执
并签发新回执，新回执注明本段原办理人。已成立的交接保持原承运人和数量，
不再改派；旧领货回执重投不能再次接货。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

ACTIVE_STATUSES = ("草稿", "待确认")


def _parse_int(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def vouchers_for_dispatch(dispatch_id: str) -> list[dict[str, Any]]:
    """返回运输任务（调度单）下的全部分段交接凭证。"""
    key = str(dispatch_id).strip()
    return [row for row in store.rows("handover")
            if str(row.get("调度单号", "")).strip() == key]


def final_segment_voucher(dispatch_id: str) -> dict[str, Any] | None:
    """返回末段（最大承运段次）当前生效的交接凭证；已改派的不参与。"""
    best: dict[str, Any] | None = None
    best_segment = 0
    for row in vouchers_for_dispatch(dispatch_id):
        if row.get("status") == "已改派":
            continue
        segment = _parse_int(row.get("承运段次"))
        if segment is not None and segment > best_segment:
            best, best_segment = row, segment
    return best


class HandoverService(BaseModuleService):
    MODULE = "handover"
    ENTITY = "交接凭证"
    OPERATION_TERM = "确认交接"
    ACTION_HOLD = None
    LIST_FIELDS = ["调度单号", "承运段次", "交付方", "接收方", "货件数量", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["调度单号", "承运段次", "交付方", "接收方", "货件数量"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已改派"]
    ACTION_RULES = {"领取回执": "待确认", "确认交接": "已确认", "提交确认": "待确认"}
    NEGATIVE_ACTIONS: list[str] = []

    def _validate_business(self, values: dict[str, Any]) -> str | None:
        dispatch_id = str(values.get("调度单号", "")).strip()
        if not any(str(d.get("id", "")) == dispatch_id for d in store.rows("dispatch")):
            return f"调度单{dispatch_id}不存在，交接凭证无法衔接运输任务"
        segment = _parse_int(values.get("承运段次"))
        if segment is None or segment <= 0:
            return "承运段次必须为大于0的整数"
        quantity = _parse_int(values.get("货件数量"))
        if quantity is None or quantity <= 0:
            return "货件数量必须为大于0的整数"
        confirmed = self._confirmed_of(dispatch_id, segment)
        if confirmed and self._content_differs(confirmed, values):
            return (f"第{segment}段交接已成立（承运人{confirmed.get('接收方')}、"
                    f"货件{confirmed.get('货件数量')}件），保持原承运人和数量，不能改派")
        return None

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        rows = store.rows(self.MODULE)
        dispatch_id = str(values.get("调度单号", "")).strip()
        segment = _parse_int(values.get("承运段次"))
        # 同段同内容重复登记：返回原记录
        for row in rows:
            if (row.get("status") != "已改派"
                    and self._same_segment(row, dispatch_id, segment)
                    and not self._content_differs(row, values)):
                return row, []
        # 改派：作废旧回执，同段只留一张生效凭证
        superseded_from = ""
        for row in rows:
            if row.get("status") in ACTIVE_STATUSES and self._same_segment(row, dispatch_id, segment):
                superseded_from = str(row.get("接收方", ""))
                row["status"] = "已改派"
                row["pending"] = False
                row["abnormal"] = True
                note = str(row.get("备注说明") or "")
                row["备注说明"] = (note + " " if note else "") + f"已改派给{values.get('接收方')}"
        entry: dict[str, Any] = {"id": max((int(r.get("id", 0)) for r in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["承运段次"] = str(segment)
        entry["货件数量"] = _parse_int(values.get("货件数量"))
        entry["登记编号"] = entry.get("登记编号") or f"HAND-{entry['id']:04d}"
        if superseded_from:
            entry["改派自"] = superseded_from
            note = str(entry.get("备注说明") or "")
            entry["备注说明"] = (note + " " if note else "") + f"改派回执：本段原办理人{superseded_from}"
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def _pre_action_check(self, entry: dict[str, Any], action: str) -> str | None:
        status = entry.get("status")
        if status == "已改派":
            return "该回执已改派作废，不能用于本段接货"
        if action in ("领取回执", "提交确认") and status == "已确认":
            return "该凭证已完成交接，不能重复领取"
        return None

    # ── 内部工具 ──

    @staticmethod
    def _same_segment(row: dict[str, Any], dispatch_id: str, segment: int | None) -> bool:
        return (str(row.get("调度单号", "")).strip() == str(dispatch_id).strip()
                and _parse_int(row.get("承运段次")) == segment)

    @staticmethod
    def _content_differs(row: dict[str, Any], values: dict[str, Any]) -> bool:
        for field in ("交付方", "接收方"):
            if str(row.get(field, "")).strip() != str(values.get(field, "")).strip():
                return True
        return _parse_int(row.get("货件数量")) != _parse_int(values.get("货件数量"))

    def _confirmed_of(self, dispatch_id: str, segment: int) -> dict[str, Any] | None:
        for row in store.rows(self.MODULE):
            if row.get("status") == "已确认" and self._same_segment(row, dispatch_id, segment):
                return row
        return None
