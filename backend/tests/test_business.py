"""确定性业务测试：覆盖19个模块的创建、校验、跨模块联动和业务规则。"""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
import unittest


class TestServicesRealDB(unittest.TestCase):
    """每个测试方法使用独立临时数据库。"""

    @classmethod
    def setUpClass(cls):
        """Ensure store singleton is initialized with test DB path."""
        pass

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db_path = str(Path(self.tmp.name) / "test.sqlite3")
        os.environ["WORKBENCH_DB"] = db_path
        # Directly modify the existing singleton (services hold a reference to it)
        from app.store import store, _txn_ctx
        _txn_ctx.set(None)
        store.path = Path(db_path)
        store.path.parent.mkdir(parents=True, exist_ok=True)
        # Recreate the database with fresh seed data
        from contextlib import closing
        import json
        from app.seed import SEED_ROWS
        with closing(store.connect()) as db, db:
            db.execute("DROP TABLE IF EXISTS modules")
            db.execute("CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)")
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [(name, json.dumps(rows, ensure_ascii=False)) for name, rows in SEED_ROWS.items()],
            )

    def tearDown(self):
        from app.store import _txn_ctx
        _txn_ctx.set(None)
        self.tmp.cleanup()

    # ── 单模块创建与校验 ──

    def test_shipment_create(self):
        from app.services.shipment import ShipmentService
        svc = ShipmentService()
        entry, missing = svc.create_entry({
            "货物品名": "水泥", "起运地": "南京", "目的地": "合肥",
            "要求到达日期": "2027-06-15",
        })
        self.assertEqual(missing, [])
        self.assertIsNotNone(entry)
        self.assertEqual(entry["status"], "草稿")

    def test_shipment_past_date(self):
        from app.services.shipment import ShipmentService
        svc = ShipmentService()
        entry, missing = svc.create_entry({
            "货物品名": "水泥", "起运地": "南京", "目的地": "合肥",
            "要求到达日期": "2020-01-01",
        })
        self.assertIsNone(entry)
        self.assertIn("今天", missing[0])

    def test_shipment_missing(self):
        from app.services.shipment import ShipmentService
        svc = ShipmentService()
        entry, missing = svc.create_entry({"货物品名": "水泥"})
        self.assertIsNone(entry)
        self.assertIn("起运地", missing)
        self.assertIn("目的地", missing)

    def test_carrier_create(self):
        from app.services.carrier import CarrierService
        svc = CarrierService()
        entry, missing = svc.create_entry({
            "公司名称": "极速物流", "运力规模": "1000", "信用评级": "A"
        })
        self.assertEqual(missing, [])
        self.assertIsNotNone(entry)
        self.assertEqual(entry["status"], "草稿")

    def test_carrier_bad_rating(self):
        from app.services.carrier import CarrierService
        svc = CarrierService()
        entry, missing = svc.create_entry({
            "公司名称": "差评物流", "运力规模": "500", "信用评级": "Z"
        })
        self.assertIsNone(entry)
        self.assertIn("信用评级", missing[0])

    def test_carrier_rating_score(self):
        from app.services.carrier import CarrierService
        svc = CarrierService()
        svc.create_entry({"公司名称": "快马", "运力规模": "200", "信用评级": "B"})
        svc.create_entry({"公司名称": "慢牛", "运力规模": "200", "信用评级": "C"})
        self.assertEqual(svc.get_rating_score("快马"), 80.0)
        self.assertEqual(svc.get_rating_score("慢牛"), 65.0)
        self.assertEqual(svc.get_rating_score("不存在"), 50.0)

    def test_bid_create(self):
        from app.services.carrier import CarrierService
        from app.services.bid import BidService
        CarrierService().create_entry({"公司名称": "快马", "运力规模": "200", "信用评级": "B"})
        svc = BidService()
        entry, missing = svc.create_entry({
            "承运商": "快马", "投标运单": "1", "报价金额": 5000.0, "承诺时效": "3"
        })
        self.assertEqual(missing, [])
        self.assertIsNotNone(entry)

    def test_bid_unknown_carrier(self):
        from app.services.bid import BidService
        svc = BidService()
        entry, missing = svc.create_entry({
            "承运商": "幽灵物流", "投标运单": "1", "报价金额": 5000.0, "承诺时效": "3"
        })
        self.assertIsNone(entry)
        self.assertIn("不存在", missing[0])

    def test_bid_bad_price(self):
        from app.services.carrier import CarrierService
        from app.services.bid import BidService
        CarrierService().create_entry({"公司名称": "快马", "运力规模": "200", "信用评级": "B"})
        svc = BidService()
        entry, missing = svc.create_entry({
            "承运商": "快马", "投标运单": "1", "报价金额": 0, "承诺时效": "3"
        })
        self.assertIsNone(entry)
        self.assertIn("报价金额", missing[0])

    def test_match_confirm(self):
        from app.services.match import MatchService
        from app.store import store
        svc = MatchService()
        entry, m = svc.create_entry({
            "推荐承运商": "快捷货运", "综合评分": "88.5", "报价排名": "1/2"
        })
        self.assertEqual(m, [])
        entry_id = entry["id"]
        result, msg = svc.run_action(entry_id, "确认匹配")
        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "已确认")

    def test_dispatch_create(self):
        from app.services.dispatch import DispatchService
        svc = DispatchService()
        entry, missing = svc.create_entry({
            "承运商": "快捷货运", "分配运单": "1", "车辆编号": "沪A12345",
            "发车时间": "2026-12-01 08:00",
        })
        self.assertEqual(missing, [])
        self.assertIsNotNone(entry)

    def test_waybill_create(self):
        from app.services.waybill import WaybillService
        svc = WaybillService()
        entry, missing = svc.create_entry({
            "调度单号": "DISP-001", "实际装车时间": "2026-12-01 09:00",
            "预计到达": "2026-12-05 18:00",
        })
        self.assertEqual(missing, [])
        self.assertIsNotNone(entry)

    def test_tracking_create_last(self):
        from app.services.tracking import TrackingService
        svc = TrackingService()
        entry, _ = svc.create_entry({
            "关联运单": "1", "当前坐标": "南京", "到达时间": "2026-12-02 10:00"
        })
        self.assertEqual(entry["status"], "草稿")
        last = svc.get_last_tracking(1)
        self.assertIsNotNone(last)
        self.assertEqual(last["当前坐标"], "南京")

    def test_receipt_create(self):
        from app.services.receipt import ReceiptService
        svc = ReceiptService()
        entry, missing = svc.create_entry({
            "运单号": "1", "收货人": "张三", "签收时间": "2026-12-10 14:00"
        })
        self.assertEqual(missing, [])
        self.assertIsNotNone(entry)

    # ── 分段交接凭证 ──

    def test_handover_create_and_confirm(self):
        from app.services.handover import HandoverService
        svc = HandoverService()
        entry, missing = svc.create_entry({
            "调度单号": "2", "承运段次": "1", "交付方": "武汉发货仓",
            "接收方": "顺达物流", "货件数量": 30,
        })
        self.assertEqual(missing, [])
        self.assertEqual(entry["status"], "草稿")
        self.assertEqual(entry["登记编号"], f"HAND-{entry['id']:04d}")
        claimed, _ = svc.run_action(entry["id"], "领取回执")
        self.assertEqual(claimed["status"], "待确认")
        confirmed, _ = svc.run_action(entry["id"], "确认交接")
        self.assertEqual(confirmed["status"], "已确认")
        self.assertFalse(confirmed["pending"])

    def test_handover_validation(self):
        from app.services.handover import HandoverService
        svc = HandoverService()
        entry, missing = svc.create_entry({
            "调度单号": "999", "承运段次": "1", "交付方": "甲",
            "接收方": "乙", "货件数量": 10,
        })
        self.assertIsNone(entry)
        self.assertIn("不存在", missing[0])
        entry, missing = svc.create_entry({
            "调度单号": "2", "承运段次": "0", "交付方": "甲",
            "接收方": "乙", "货件数量": 10,
        })
        self.assertIsNone(entry)
        self.assertIn("承运段次", missing[0])
        entry, missing = svc.create_entry({
            "调度单号": "2", "承运段次": "1", "交付方": "甲",
            "接收方": "乙", "货件数量": 0,
        })
        self.assertIsNone(entry)
        self.assertIn("货件数量", missing[0])

    def test_confirmed_handover_keeps_original_carrier(self):
        """已成立的第一段交接保持原承运人和数量，同内容重投返回原记录。"""
        from app.services.handover import HandoverService
        svc = HandoverService()
        # 种子数据：调度单1第1段交接已确认（快捷货运，50件）
        entry, missing = svc.create_entry({
            "调度单号": "1", "承运段次": "1", "交付方": "上海发货仓",
            "接收方": "别人", "货件数量": 50,
        })
        self.assertIsNone(entry)
        self.assertIn("不能改派", missing[0])
        original = svc.get_entry(1)
        self.assertEqual(original["接收方"], "快捷货运")
        self.assertEqual(original["货件数量"], 50)
        self.assertEqual(original["status"], "已确认")
        again, missing = svc.create_entry({
            "调度单号": "1", "承运段次": "1", "交付方": "上海发货仓",
            "接收方": "快捷货运", "货件数量": 50,
        })
        self.assertEqual(missing, [])
        self.assertEqual(again["id"], 1)

    def test_reassign_issues_new_receipt_and_voids_old(self):
        """改派后旧领货回执作废，新回执注明本段原办理人，同段只留一张生效凭证。"""
        from app.services.handover import HandoverService
        from app.store import store
        svc = HandoverService()
        # 种子数据：调度单1第2段待确认（原接收方顺达物流）
        entry, missing = svc.create_entry({
            "调度单号": "1", "承运段次": "2", "交付方": "快捷货运",
            "接收方": "丙", "货件数量": 50,
        })
        self.assertEqual(missing, [])
        self.assertEqual(entry["接收方"], "丙")
        self.assertEqual(entry["改派自"], "顺达物流")
        old = svc.get_entry(2)
        self.assertEqual(old["status"], "已改派")
        # 旧领货回执重投不能接货
        result, msg = svc.run_action(2, "确认交接")
        self.assertIsNone(result)
        self.assertIn("改派", msg)
        # 新回执可以领取并确认接货
        svc.run_action(entry["id"], "领取回执")
        result, _ = svc.run_action(entry["id"], "确认交接")
        self.assertEqual(result["status"], "已确认")
        active = [r for r in store.rows("handover")
                  if str(r.get("调度单号")) == "1" and str(r.get("承运段次")) == "2"
                  and r.get("status") != "已改派"]
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["接收方"], "丙")

    def test_signoff_blocked_when_final_segment_unconfirmed(self):
        """上一段交接凭证不能代替末段办整票签收。"""
        from app.services.receipt import ReceiptService
        from app.store import store
        svc = ReceiptService()
        # 种子数据：调度单1第1段已确认、第2段（末段）仅待确认
        entry, _ = svc.create_entry({
            "运单号": "1", "收货人": "刘建", "签收时间": "2026-12-10 14:00"
        })
        result, msg = svc.run_action(entry["id"], "确认签收")
        self.assertIsNone(result)
        self.assertIn("末段", msg)
        self.assertIn("上一段", msg)
        self.assertEqual(store.find("waybill", 1)["签收状态"], "未签收")

    def test_signoff_without_segmentation_still_works(self):
        """非分段运输的运单保持原有签收流程。"""
        from app.services.receipt import ReceiptService
        from app.services.waybill import WaybillService
        from app.store import store
        wb, _ = WaybillService().create_entry({
            "调度单号": "D-001", "实际装车时间": "2026-12-01 09:00",
            "预计到达": "2026-12-05 18:00",
        })
        svc = ReceiptService()
        entry, _ = svc.create_entry({
            "运单号": str(wb["id"]), "收货人": "张三", "签收时间": "2026-12-10 14:00"
        })
        result, _ = svc.run_action(entry["id"], "确认签收")
        self.assertIsNotNone(result)
        self.assertEqual(store.find("waybill", wb["id"])["签收状态"], "已签收")

    def test_segmented_signoff_after_reassign(self):
        """改派后只有新回执能接货；收货方凭末段交接凭证整票签收，调度关闭该段。"""
        from app.services.handover import HandoverService
        from app.services.receipt import ReceiptService
        from app.store import store
        hand_svc = HandoverService()
        # 种子数据：调度单1第1段已确认（快捷货运），第2段原派顺达物流（待确认）
        new_voucher, missing = hand_svc.create_entry({
            "调度单号": "1", "承运段次": "2", "交付方": "快捷货运",
            "接收方": "丙", "货件数量": 50,
        })
        self.assertEqual(missing, [])
        # 顺达物流的旧回执重投失败，丙的新回执确认接货
        result, _ = hand_svc.run_action(2, "确认交接")
        self.assertIsNone(result)
        hand_svc.run_action(new_voucher["id"], "领取回执")
        confirmed, _ = hand_svc.run_action(new_voucher["id"], "确认交接")
        self.assertEqual(confirmed["status"], "已确认")
        # 收货方整票签收：核验实际末段承运人和交货件
        rec_svc = ReceiptService()
        rec, _ = rec_svc.create_entry({
            "运单号": "1", "收货人": "刘建", "签收时间": "2026-12-10 14:00"
        })
        signed, msg = rec_svc.run_action(rec["id"], "确认签收")
        self.assertIsNotNone(signed, msg)
        wb = store.find("waybill", 1)
        self.assertEqual(wb["签收状态"], "已签收")
        self.assertEqual(wb["末段承运人"], "丙")
        self.assertEqual(wb["交货件数"], 50)
        disp = store.find("dispatch", 1)
        self.assertEqual(disp["段关闭状态"], "已关闭")

    def test_segment_relay_reassign_race(self):
        """上一段送到与改派同时发生：乙的旧回执与丙的新回执只有一笔能接着办签收。"""
        import threading
        from app.services.dispatch import DispatchService
        from app.services.handover import HandoverService
        from app.services.receipt import ReceiptService
        from app.store import store

        disp_svc = DispatchService()
        disp, _ = disp_svc.create_entry({
            "承运商": "快捷货运", "分配运单": "1", "车辆编号": "沪A12345",
            "发车时间": "2026-12-01 08:00",
        })
        disp_svc.run_action(disp["id"], "下发调度")
        dispatch_id = str(disp["id"])
        waybill = next(w for w in store.rows("waybill")
                       if str(w.get("调度单号")) == dispatch_id)

        hand_svc = HandoverService()
        # 第一段交接已成立
        seg1, _ = hand_svc.create_entry({
            "调度单号": dispatch_id, "承运段次": "1", "交付方": "上海发货仓",
            "接收方": "快捷货运", "货件数量": 50,
        })
        hand_svc.run_action(seg1["id"], "领取回执")
        hand_svc.run_action(seg1["id"], "确认交接")
        # 第二段原派给乙，乙已领取回执
        seg2_yi, _ = hand_svc.create_entry({
            "调度单号": dispatch_id, "承运段次": "2", "交付方": "快捷货运",
            "接收方": "乙", "货件数量": 50,
        })
        hand_svc.run_action(seg2_yi["id"], "领取回执")

        barrier = threading.Barrier(2)
        outcome: dict = {}

        def reassign_to_bing():
            barrier.wait()
            entry, _ = hand_svc.create_entry({
                "调度单号": dispatch_id, "承运段次": "2", "交付方": "快捷货运",
                "接收方": "丙", "货件数量": 50,
            })
            outcome["丙登记"] = entry

        def yi_confirms_with_old_receipt():
            barrier.wait()
            entry, _ = hand_svc.run_action(seg2_yi["id"], "确认交接")
            outcome["乙确认"] = entry

        threads = [threading.Thread(target=reassign_to_bing),
                   threading.Thread(target=yi_confirms_with_old_receipt)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        yi_won = outcome["乙确认"] is not None
        bing_won = outcome["丙登记"] is not None
        # 对这批货只有一个人能以第二段承运方身份接收
        self.assertNotEqual(yi_won, bing_won)
        active = [r for r in store.rows("handover")
                  if str(r.get("调度单号")) == dispatch_id
                  and str(r.get("承运段次")) == "2"
                  and r.get("status") != "已改派"]
        self.assertEqual(len(active), 1)

        # 输家重投旧回执不会改变结果；查哪一笔能接着办签收
        again, _ = hand_svc.run_action(seg2_yi["id"], "确认交接")
        if bing_won:
            self.assertIsNone(again)  # 乙的旧回执已改派作废
            winner = outcome["丙登记"]
            self.assertEqual(winner.get("改派自"), "乙")
            hand_svc.run_action(winner["id"], "领取回执")
            hand_svc.run_action(winner["id"], "确认交接")
            expected_carrier = "丙"
        else:
            self.assertIsNotNone(again)  # 乙已确认，重投幂等返回原记录
            expected_carrier = "乙"
        # 已经成立的第一段交接保持原承运人和数量
        seg1_after = hand_svc.get_entry(seg1["id"])
        self.assertEqual(seg1_after["接收方"], "快捷货运")
        self.assertEqual(seg1_after["货件数量"], 50)
        self.assertEqual(seg1_after["status"], "已确认")
        # 末段确认后收货方整票签收，通知调度关闭该段
        rec_svc = ReceiptService()
        rec, _ = rec_svc.create_entry({
            "运单号": str(waybill["id"]), "收货人": "刘建",
            "签收时间": "2026-12-10 14:00",
        })
        signed, msg = rec_svc.run_action(rec["id"], "确认签收")
        self.assertIsNotNone(signed, msg)
        wb_after = store.find("waybill", waybill["id"])
        self.assertEqual(wb_after["签收状态"], "已签收")
        self.assertEqual(wb_after["末段承运人"], expected_carrier)
        self.assertEqual(wb_after["交货件数"], 50)
        self.assertEqual(store.find("dispatch", disp["id"])["段关闭状态"], "已关闭")

    def test_incident_type_validation(self):
        from app.services.incident import IncidentService
        svc = IncidentService()
        entry, _ = svc.create_entry({
            "事件类型": "延误", "关联运单": "1", "发生时间": "2026-12-03 08:00"
        })
        self.assertIsNotNone(entry)

        entry, missing = svc.create_entry({
            "事件类型": "车祸", "关联运单": "1", "发生时间": "2026-12-03 08:00"
        })
        self.assertIsNone(entry)
        self.assertIn("事件类型", missing[0])

    def test_incident_count(self):
        from app.services.incident import IncidentService
        svc = IncidentService()
        svc.create_entry({"事件类型": "延误", "关联运单": "99", "发生时间": "2026-12-01 08:00"})
        svc.create_entry({"事件类型": "货损", "关联运单": "99", "发生时间": "2026-12-02 08:00"})
        self.assertEqual(svc.count_incidents(99), 2)

    def test_settlement_compute(self):
        from app.services.contract_ship import ContractShipService
        from app.services.waybill import WaybillService
        from app.services.settlement import SettlementService
        ct_e, _ = ContractShipService().create_entry({
            "承运商": "快马", "合同期限": "2026-01至2026-12", "运费单价": "6000"
        })
        ContractShipService().run_action(ct_e["id"], "签订合同")
        wb_svc = WaybillService()
        for i in range(5):
            wb, _ = wb_svc.create_entry({
                "调度单号": f"D-{i}", "实际装车时间": "2026-12-01 09:00",
                "预计到达": "2026-12-05 18:00",
            })
            wb_svc.run_action(wb["id"], "核发运单")
        result = SettlementService().compute_settlement("快马", "2026-12")
        self.assertIsNotNone(result)
        self.assertIn("36000", str(result["运费总额"]))

    def test_rating_composite(self):
        from app.services.rating import RatingService
        svc = RatingService()
        svc.create_entry({"承运商": "快马", "准时率": "95.0", "完好率": "98.0"})
        score = svc.get_composite_score("快马")
        self.assertAlmostEqual(score, 91.5, places=1)

    def test_rating_out_of_range(self):
        from app.services.rating import RatingService
        svc = RatingService()
        entry, missing = svc.create_entry({
            "承运商": "某物流", "准时率": "120", "完好率": "95"
        })
        self.assertIsNone(entry)
        self.assertIn("准时率", missing[0])

    def test_route_lookup(self):
        from app.services.route import RouteService
        svc = RouteService()
        entry, _ = svc.create_entry({
            "起点城市": "北京", "终点城市": "天津", "标准里程": "120"
        })
        self.assertIsNotNone(entry)
        svc.run_action(entry["id"], "维护线路")
        info = svc.get_route_info("北京", "天津")
        self.assertIsNotNone(info)

    def test_cargo_audit(self):
        from app.services.cargo_audit import CargoAuditService
        svc = CargoAuditService()
        entry, _ = svc.create_entry({
            "运单号": "1", "品名对照": "一致", "数量核对": 100, "包装状况": "完好"
        })
        self.assertIsNotNone(entry)
        entry, missing = svc.create_entry({
            "运单号": "1", "品名对照": "一致", "数量核对": 100, "包装状况": "粉碎"
        })
        self.assertIsNone(entry)
        self.assertIn("包装状况", missing[0])
        entry, missing = svc.create_entry({
            "运单号": "1", "品名对照": "一致", "数量核对": 0
        })
        self.assertIsNone(entry)

    def test_insurance_premium(self):
        from app.services.insurance import InsuranceService
        svc = InsuranceService()
        self.assertEqual(svc.compute_premium(100000, 2.5), 250.0)
        self.assertEqual(svc.compute_premium(500000, 3.0), 1500.0)

    def test_insurance_create(self):
        from app.services.insurance import InsuranceService
        svc = InsuranceService()
        entry, _ = svc.create_entry({
            "运单号": "1", "货值金额": 500000, "保费费率": "2.5"
        })
        self.assertIsNotNone(entry)
        self.assertIn("INS-", entry["保单号"])

    def test_contract_ship(self):
        from app.services.contract_ship import ContractShipService
        svc = ContractShipService()
        entry, _ = svc.create_entry({
            "承运商": "快马", "合同期限": "2026-01至2027-12",
            "运费单价": "6500", "结算方式": "月结"
        })
        self.assertIsNotNone(entry)
        entry, missing = svc.create_entry({
            "承运商": "慢牛", "合同期限": "2026-01至2026-12",
            "运费单价": "5000", "结算方式": "周结"
        })
        self.assertIsNone(entry)
        self.assertIn("结算方式", missing[0])

    def test_contract_unit_price(self):
        from app.services.contract_ship import ContractShipService
        svc = ContractShipService()
        entry, _ = svc.create_entry({
            "承运商": "快马", "合同期限": "2026-01至2027-12", "运费单价": "6500"
        })
        eid = entry["id"]
        svc.run_action(eid, "签订合同")
        price = svc.get_unit_price("快马")
        self.assertEqual(price, 6500.0)

    def test_return_goods(self):
        from app.services.return_goods import ReturnGoodsService
        svc = ReturnGoodsService()
        entry, _ = svc.create_entry({
            "原运单号": "1", "退货原因": "运输损坏", "退货数量": 5
        })
        self.assertIsNotNone(entry)
        entry, missing = svc.create_entry({
            "原运单号": "1", "退货原因": "不想要了", "退货数量": 5
        })
        self.assertIsNone(entry)

    def test_performance_evaluate(self):
        from app.services.rating import RatingService
        from app.services.performance import PerformanceService
        RatingService().create_entry({"承运商": "快马", "准时率": "95.0", "完好率": "98.0"})
        result = PerformanceService().evaluate_carrier("快马", "2026-Q3")
        self.assertIsNotNone(result)
        self.assertGreaterEqual(result["综合得分"], 80)

    def test_urge_auto_count(self):
        from app.services.urge import UrgeService
        svc = UrgeService()
        e1, _ = svc.create_entry({"被催运单": "99", "催办原因": "超时未发车"})
        self.assertEqual(e1["催办次数"], "1")
        e2, _ = svc.create_entry({"被催运单": "99", "催办原因": "在途延迟"})
        self.assertEqual(e2["催办次数"], "2")

    def test_urge_invalid_reason(self):
        from app.services.urge import UrgeService
        svc = UrgeService()
        entry, missing = svc.create_entry({
            "被催运单": "1", "催办原因": "心情不好"
        })
        self.assertIsNone(entry)

    # ── 跨模块业务流程 ──

    def test_full_bidding_workflow(self):
        from app.services.shipment import ShipmentService
        from app.services.carrier import CarrierService
        from app.services.bid import BidService
        from app.services.match import MatchService
        from app.services.dispatch import DispatchService
        from app.services.rating import RatingService
        from app.services.receipt import ReceiptService
        from app.store import store

        ship_svc = ShipmentService()
        shipment, _ = ship_svc.create_entry({
            "货物品名": "钢材", "起运地": "上海", "目的地": "武汉", "要求到达日期": "2027-06-15"
        })
        ship_svc.run_action(shipment["id"], "发布需求")

        carrier_svc = CarrierService()
        carrier_svc.create_entry({"公司名称": "顺达物流", "运力规模": "500", "信用评级": "A"})
        carrier_svc.create_entry({"公司名称": "快捷货运", "运力规模": "300", "信用评级": "B"})

        RatingService().create_entry({"承运商": "顺达物流", "准时率": "95.0", "完好率": "98.0"})
        RatingService().create_entry({"承运商": "快捷货运", "准时率": "88.0", "完好率": "92.0"})

        bid_svc = BidService()
        bid1, _ = bid_svc.create_entry({
            "承运商": "顺达物流", "投标运单": str(shipment["id"]),
            "报价金额": 10000.0, "承诺时效": "5",
        })
        bid_svc.run_action(bid1["id"], "提交报价")
        bid2, _ = bid_svc.create_entry({
            "承运商": "快捷货运", "投标运单": str(shipment["id"]),
            "报价金额": 8500.0, "承诺时效": "4",
        })
        bid_svc.run_action(bid2["id"], "提交报价")

        match_result = MatchService().run_matching(shipment["id"])
        self.assertIsNotNone(match_result)
        self.assertGreater(match_result["综合评分"], 0)
        MatchService().run_action(match_result["id"], "确认匹配")

        disp, _ = DispatchService().create_entry({
            "承运商": match_result["推荐承运商"],
            "分配运单": str(shipment["id"]),
            "车辆编号": "沪A12345",
            "发车时间": "2026-12-01 08:00",
        })
        DispatchService().run_action(disp["id"], "下发调度")

        waybill_rows = store.rows("waybill")
        self.assertGreater(len(waybill_rows), 0)

    def test_carrier_rating_affects_matching(self):
        from app.services.shipment import ShipmentService
        from app.services.carrier import CarrierService
        from app.services.bid import BidService
        from app.services.match import MatchService
        from app.services.rating import RatingService

        CarrierService().create_entry({"公司名称": "A级物流", "运力规模": "500", "信用评级": "A"})
        CarrierService().create_entry({"公司名称": "D级物流", "运力规模": "500", "信用评级": "D"})
        RatingService().create_entry({"承运商": "A级物流", "准时率": "95.0", "完好率": "98.0"})
        RatingService().create_entry({"承运商": "D级物流", "准时率": "60.0", "完好率": "70.0"})

        shipment, _ = ShipmentService().create_entry({
            "货物品名": "建材", "起运地": "杭州", "目的地": "南京", "要求到达日期": "2027-06-15"
        })

        bid_svc = BidService()
        bid1, _ = bid_svc.create_entry({
            "承运商": "A级物流", "投标运单": str(shipment["id"]),
            "报价金额": 5000.0, "承诺时效": "3",
        })
        bid_svc.run_action(bid1["id"], "提交报价")
        bid2, _ = bid_svc.create_entry({
            "承运商": "D级物流", "投标运单": str(shipment["id"]),
            "报价金额": 5000.0, "承诺时效": "3",
        })
        bid_svc.run_action(bid2["id"], "提交报价")

        result = MatchService().run_matching(shipment["id"])
        self.assertIsNotNone(result)
        self.assertEqual(result["推荐承运商"], "A级物流")

    def test_settlement_calculation(self):
        from app.services.contract_ship import ContractShipService
        from app.services.waybill import WaybillService
        from app.services.settlement import SettlementService

        ct_e, _ = ContractShipService().create_entry({
            "承运商": "快马", "合同期限": "2026全年", "运费单价": "6000"
        })
        ContractShipService().run_action(ct_e["id"], "签订合同")
        wb_svc = WaybillService()
        for i in range(5):
            wb, _ = wb_svc.create_entry({
                "调度单号": f"D-{i}", "实际装车时间": "2026-12-01 09:00",
                "预计到达": "2026-12-05 18:00",
            })
            wb_svc.run_action(wb["id"], "核发运单")
        result = SettlementService().compute_settlement("快马", "2026-12")
        self.assertIsNotNone(result)
        self.assertIn("36000", str(result["运费总额"]))

    def test_incident_marks_abnormal(self):
        from app.services.waybill import WaybillService
        from app.services.incident import IncidentService
        from app.store import store

        wb, _ = WaybillService().create_entry({
            "调度单号": "D-001", "实际装车时间": "2026-12-01 09:00",
            "预计到达": "2026-12-05 18:00",
        })
        inc, _ = IncidentService().create_entry({
            "事件类型": "货损", "关联运单": str(wb["id"]),
            "发生时间": "2026-12-03 10:00",
        })
        IncidentService().run_action(inc["id"], "提交事件")
        wb_after = store.find("waybill", wb["id"])
        self.assertTrue(wb_after.get("abnormal"))

    def test_tracking_updates_eta(self):
        from app.services.waybill import WaybillService
        from app.services.tracking import TrackingService
        from app.store import store

        wb, _ = WaybillService().create_entry({
            "调度单号": "D-001", "实际装车时间": "2026-12-01 09:00",
            "预计到达": "2026-12-05 18:00",
        })
        tr, _ = TrackingService().create_entry({
            "关联运单": str(wb["id"]), "当前坐标": "服务区A",
            "到达时间": "2026-12-03 14:00",
        })
        TrackingService().run_action(tr["id"], "上报位置")
        wb_after = store.find("waybill", wb["id"])
        self.assertNotEqual(wb_after["预计到达"], "2026-12-05 18:00")

    def test_return_marks_abnormal(self):
        from app.services.waybill import WaybillService
        from app.services.return_goods import ReturnGoodsService
        from app.store import store

        wb, _ = WaybillService().create_entry({
            "调度单号": "D-001", "实际装车时间": "2026-12-01 09:00",
            "预计到达": "2026-12-05 18:00",
        })
        ret, _ = ReturnGoodsService().create_entry({
            "原运单号": str(wb["id"]), "退货原因": "质量问题", "退货数量": 3,
        })
        ReturnGoodsService().run_action(ret["id"], "处理退货")
        wb_after = store.find("waybill", wb["id"])
        self.assertTrue(wb_after.get("abnormal"))

    def test_shipment_status_flow(self):
        from app.services.shipment import ShipmentService
        svc = ShipmentService()
        entry, _ = svc.create_entry({
            "货物品名": "水泥", "起运地": "南京", "目的地": "合肥",
            "要求到达日期": "2027-06-15",
        })
        self.assertEqual(entry["status"], "草稿")
        eid = entry["id"]
        svc.run_action(eid, "提交确认")
        entry2 = svc.get_entry(eid)
        self.assertIsNotNone(entry2)
        self.assertEqual(entry2["status"], "待确认")
        svc.run_action(eid, "发布需求")
        entry3 = svc.get_entry(eid)
        self.assertIsNotNone(entry3)
        self.assertEqual(entry3["status"], "已确认")
        svc.run_action(eid, "撤回记录")
        entry4 = svc.get_entry(eid)
        self.assertIsNotNone(entry4)
        self.assertEqual(entry4["status"], "已撤回")

    def test_discoverable_actions(self):
        from app.services.shipment import ShipmentService
        from app.services.carrier import CarrierService
        from app.services.bid import BidService
        from app.services.match import MatchService
        from app.services.dispatch import DispatchService
        from app.services.waybill import WaybillService
        from app.services.tracking import TrackingService
        from app.services.handover import HandoverService
        from app.services.receipt import ReceiptService
        from app.services.incident import IncidentService
        from app.services.settlement import SettlementService
        from app.services.rating import RatingService
        from app.services.route import RouteService
        from app.services.cargo_audit import CargoAuditService
        from app.services.insurance import InsuranceService
        from app.services.contract_ship import ContractShipService
        from app.services.return_goods import ReturnGoodsService
        from app.services.performance import PerformanceService
        from app.services.urge import UrgeService

        services = [
            ShipmentService(), CarrierService(), BidService(), MatchService(),
            DispatchService(), WaybillService(), TrackingService(), HandoverService(),
            ReceiptService(),
            IncidentService(), SettlementService(), RatingService(), RouteService(),
            CargoAuditService(), InsuranceService(), ContractShipService(),
            ReturnGoodsService(), PerformanceService(), UrgeService(),
        ]
        for svc in services:
            self.assertTrue(hasattr(svc, "ACTION_RULES"))
            self.assertTrue(hasattr(svc, "LIST_FIELDS"))
            self.assertTrue(len(svc.LIST_FIELDS) > 3)