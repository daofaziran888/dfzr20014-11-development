"""签收回执领域服务：收货人确认签收，签收后自动更新运单签收状态。

签收权限：分段运输的运单必须凭末段交接凭证办理整票签收，核验实际末段
承运人和交货件；上一段交接凭证不能代替末段。整票完成后通知调度关闭该段。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.handover import final_segment_voucher, vouchers_for_dispatch
from app.store import store


class ReceiptService(BaseModuleService):
    MODULE = "receipt"
    ENTITY = "签收单"
    OPERATION_TERM = "确认签收"
    ACTION_HOLD = None
    LIST_FIELDS = ["运单号", "收货人", "签收时间", "异常备注", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["运单号", "收货人", "签收时间"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认签收": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _pre_action_check(self, entry: dict[str, Any], action: str) -> str | None:
        """签收权限核验：分段运输必须末段交接已确认，上一段不能代替末段。"""
        if action != "确认签收":
            return None
        waybill = self._waybill_of(entry)
        if waybill is None:
            return None
        dispatch_id = str(waybill.get("调度单号", "")).strip()
        if not vouchers_for_dispatch(dispatch_id):
            return None  # 非分段运输，无需交接凭证
        final = final_segment_voucher(dispatch_id)
        if final is None or final.get("status") != "已确认":
            segment = final.get("承运段次") if final else "末"
            return (f"第{segment}段（末段）交接凭证未确认，签收权限不足："
                    "上一段交接不能代替末段办整票签收")
        return None

    @staticmethod
    def _waybill_of(entry: dict[str, Any]) -> dict[str, Any] | None:
        waybill_id = str(entry.get("运单号", "")).strip()
        for wb in store.rows("waybill"):
            if str(wb.get("id", "")) == waybill_id:
                return wb
        return None

    def _cross_module_side_effect(self, entry: dict[str, Any], action: str) -> None:
        """确认签收后更新运单签收状态；分段运输凭末段交接凭证登记核验结果并通知调度关闭该段。"""
        if action != "确认签收" or entry.get("status") != "已确认":
            return
        waybill_id = str(entry.get("运单号", ""))
        waybill = self._waybill_of(entry)
        dispatch_id = str(waybill.get("调度单号", "")).strip() if waybill else ""
        final = final_segment_voucher(dispatch_id) if dispatch_id else None
        if final is not None and final.get("status") != "已确认":
            final = None
        voucher_no = final.get("登记编号", "") if final else ""
        with store.edit("waybill"):
            for wb in store.rows("waybill"):
                if str(wb.get("id", "")) != waybill_id:
                    continue
                wb["签收状态"] = "已签收"
                if entry.get("异常备注"):
                    wb["异常备注"] = entry.get("异常备注", "")
                    wb["abnormal"] = True
                if final and not wb.get("末段承运人"):
                    wb["末段承运人"] = final.get("接收方", "")
                    wb["交货件数"] = final.get("货件数量", "")
                    note = str(wb.get("备注说明") or "")
                    wb["备注说明"] = (note + " " if note else "") + (
                        f"末段凭证{voucher_no}核验：实际末段承运人{final.get('接收方', '')}，"
                        f"交货{final.get('货件数量', '')}件")
                break
        if not final or not dispatch_id:
            return
        # 整票完成，通知调度关闭该段
        with store.edit("dispatch"):
            for disp in store.rows("dispatch"):
                if str(disp.get("id", "")) != dispatch_id:
                    continue
                if disp.get("段关闭状态") != "已关闭":
                    disp["段关闭状态"] = "已关闭"
                    note = str(disp.get("备注说明") or "")
                    disp["备注说明"] = (note + " " if note else "") + (
                        f"末段已整票签收（凭证{voucher_no}），调度关闭该段")
                    disp["pending"] = False
                break
