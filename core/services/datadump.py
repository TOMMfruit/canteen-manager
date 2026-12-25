"""全量数据导出：把库里的业务数据摊成一份 Excel，一个业务域一张表。

为什么要有这个模块
------------------
原来「导出数据」只吐一个 ``.db`` 文件。那其实是一份**整库备份**——只有本软件的
「恢复备份」认得，Excel 打不开、记事本打开是二进制乱码，人根本看不出导出了什么。

``.db`` 还是得留：换机器、回滚整库只有它管用。但给人看的东西必须是 Excel：
一屏能看到表头、能筛选、能求和，才算「导出了什么一目了然」。

所以这边做的是**只读快照**：按业务域把表连起来（用名称替掉外键 ID），
一个 sheet 一个话题，第一张 sheet 是总览，列出每张表有多少行。
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from pathlib import Path
from typing import Any, Sequence

from core.services import reports
from core.services.reports import DATE, INT, MONEY, NUM, TEXT

# 每条：(sheet 名, 这个 sheet 讲什么, SQL, 列定义)
# 列定义沿用报表那套 (key, 标题, 宽度, 类型)，宽度单位跟报表一致（约 1/7 个字符宽）
SHEETS: tuple[tuple[str, str, str, tuple], ...] = (
    ("食材台账", "每种食材的规格、结存、单价与库存金额", """
        SELECT i.category AS category, i.name AS name,
               COALESCE(i.spec, '') AS spec, i.unit AS unit,
               COALESCE(SUM(b.remaining), 0) AS balance,
               i.safety_stock AS safety,
               i.current_price AS price,
               ROUND(COALESCE(SUM(b.remaining), 0) * i.current_price, 2) AS amount,
               i.shelf_life_days AS shelf_life,
               CASE WHEN i.is_allergen = 1 THEN '是' ELSE '' END AS allergen,
               COALESCE(i.allergen_tags, '') AS allergen_tags,
               CASE WHEN i.is_active = 1 THEN '在用' ELSE '停用' END AS state
          FROM ingredient i
          LEFT JOIN stock_batch b ON b.ingredient_id = i.id
         GROUP BY i.id
         ORDER BY i.category, i.name
    """, (("category", "分类", 84, TEXT), ("name", "食材", 130, TEXT),
          ("spec", "规格", 140, TEXT), ("unit", "单位", 52, TEXT),
          ("balance", "结存", 76, NUM), ("safety", "安全库存", 82, NUM),
          ("price", "参考单价", 88, MONEY), ("amount", "库存金额", 96, MONEY),
          ("shelf_life", "保质期(天)", 88, INT), ("allergen", "含过敏原", 76, TEXT),
          ("allergen_tags", "过敏原", 130, TEXT), ("state", "状态", 60, TEXT))),

    ("库存批次", "每个入库批次的余量、单价与到期日（先进先出就靠它）", """
        SELECT b.batch_no AS batch_no, i.name AS ingredient, i.unit AS unit,
               b.quantity_in AS qty_in, b.remaining AS remaining,
               b.unit_price AS price,
               ROUND(b.remaining * b.unit_price, 2) AS amount,
               b.production_date AS made, b.expire_date AS expire,
               CAST(julianday(b.expire_date) - julianday(date('now', 'localtime'))
                    AS INTEGER) AS days_left,
               COALESCE(b.supplier, '') AS supplier
          FROM stock_batch b
          JOIN ingredient i ON i.id = b.ingredient_id
         ORDER BY b.expire_date, i.name
    """, (("batch_no", "批次号", 110, TEXT), ("ingredient", "食材", 130, TEXT),
          ("unit", "单位", 52, TEXT), ("qty_in", "入库量", 78, NUM),
          ("remaining", "余量", 78, NUM), ("price", "入库单价", 88, MONEY),
          ("amount", "余量金额", 96, MONEY), ("made", "生产日期", 96, DATE),
          ("expire", "到期日", 96, DATE), ("days_left", "剩余天数", 82, INT),
          ("supplier", "供应商", 140, TEXT))),

    ("出入库流水", "每一次入库、出库、报损、盘盈亏的原始流水（改了会留痕）", """
        SELECT t.occurred_at AS at_time, i.name AS ingredient,
               COALESCE(b.batch_no, '') AS batch_no,
               CASE t.tx_type WHEN 'in' THEN '入库' WHEN 'out' THEN '出库'
                    WHEN 'waste' THEN '报损' WHEN 'adjust' THEN '盘盈亏'
                    WHEN 'reversal' THEN '冲正' ELSE t.tx_type END AS tx_type,
               t.quantity AS qty, COALESCE(t.unit_price, 0) AS price,
               ROUND(t.quantity * COALESCE(t.unit_price, 0), 2) AS amount,
               COALESCE(t.operator, '') AS operator, COALESCE(t.note, '') AS note
          FROM stock_transaction t
          JOIN ingredient i ON i.id = t.ingredient_id
          LEFT JOIN stock_batch b ON b.id = t.batch_id
         ORDER BY t.occurred_at DESC
    """, (("at_time", "时间", 130, TEXT), ("ingredient", "食材", 130, TEXT),
          ("batch_no", "批次号", 110, TEXT), ("tx_type", "类型", 66, TEXT),
          ("qty", "数量", 76, NUM), ("price", "单价", 82, MONEY),
          ("amount", "金额", 92, MONEY), ("operator", "经办人", 82, TEXT),
          ("note", "备注", 150, TEXT))),

    ("菜品档案", "每道菜的售价、单份成本与毛利", """
        SELECT d.category AS category, d.name AS name,
               COALESCE(d.taste, '') AS taste,
               d.cost_price AS cost, d.sale_price AS sale,
               ROUND(d.sale_price - d.cost_price, 2) AS margin,
               CASE WHEN d.sale_price > 0
                    THEN ROUND((d.sale_price - d.cost_price) / d.sale_price * 100, 1)
                    ELSE 0 END AS margin_rate,
               COALESCE(d.allergen_tags, '') AS allergen,
               COALESCE(d.nutrition, '') AS nutrition,
               CASE WHEN d.is_active = 1 THEN '在售' ELSE '停售' END AS state
          FROM dish d
         ORDER BY d.category, d.name
    """, (("category", "分类", 84, TEXT), ("name", "菜品", 140, TEXT),
          ("taste", "口味", 70, TEXT), ("cost", "单份成本", 90, MONEY),
          ("sale", "售价", 80, MONEY), ("margin", "毛利", 80, MONEY),
          ("margin_rate", "毛利率(%)", 88, NUM), ("allergen", "过敏原", 120, TEXT),
          ("nutrition", "营养", 120, TEXT), ("state", "状态", 60, TEXT))),

    ("菜品配料", "每道菜用了哪些食材、净重多少（成本就是从这里算的）", """
        SELECT d.name AS dish, i.name AS ingredient, i.unit AS unit,
               r.net_weight AS net_weight, r.yield_rate AS yield_rate,
               ROUND(r.net_weight / CASE WHEN r.yield_rate > 0
                     THEN r.yield_rate ELSE 1 END, 3) AS gross_weight,
               i.current_price AS price,
               ROUND(r.net_weight / CASE WHEN r.yield_rate > 0
                     THEN r.yield_rate ELSE 1 END * i.current_price, 2) AS cost
          FROM recipe_item r
          JOIN dish d ON d.id = r.dish_id
          JOIN ingredient i ON i.id = r.ingredient_id
         ORDER BY d.name, i.name
    """, (("dish", "菜品", 140, TEXT), ("ingredient", "食材", 130, TEXT),
          ("unit", "单位", 52, TEXT), ("net_weight", "净重", 76, NUM),
          ("yield_rate", "出成率", 76, NUM), ("gross_weight", "毛重", 76, NUM),
          ("price", "单价", 82, MONEY), ("cost", "成本", 82, MONEY))),

    ("每日菜单", "每天每餐排了什么，发布了没有", """
        SELECT m.menu_date AS menu_date,
               CASE m.meal_type WHEN 'breakfast' THEN '早餐' WHEN 'lunch' THEN '午餐'
                    WHEN 'dinner' THEN '晚餐' ELSE '加餐' END AS meal,
               m.title AS title,
               CASE m.status WHEN 'draft' THEN '草稿' WHEN 'published' THEN '已发布'
                    ELSE m.status END AS state,
               COUNT(mi.id) AS dish_count,
               COALESCE(SUM(mi.planned_portions), 0) AS portions,
               COALESCE(m.created_by, '') AS created_by
          FROM menu m
          LEFT JOIN menu_item mi ON mi.menu_id = m.id
         GROUP BY m.id
         ORDER BY m.menu_date DESC, m.meal_type
    """, (("menu_date", "日期", 96, DATE), ("meal", "餐次", 66, TEXT),
          ("title", "菜单标题", 220, TEXT), ("state", "状态", 70, TEXT),
          ("dish_count", "菜品数", 76, INT), ("portions", "计划份数", 86, INT),
          ("created_by", "制定人", 82, TEXT))),

    ("菜单明细", "一张菜单里具体哪道菜、在哪个窗口、备多少份", """
        SELECT m.menu_date AS menu_date,
               CASE m.meal_type WHEN 'breakfast' THEN '早餐' WHEN 'lunch' THEN '午餐'
                    WHEN 'dinner' THEN '晚餐' ELSE '加餐' END AS meal,
               d.name AS dish, d.category AS category,
               mi.planned_portions AS portions,
               COALESCE(mi.remark, '') AS window,
               CASE m.status WHEN 'draft' THEN '草稿' ELSE '已发布' END AS state
          FROM menu_item mi
          JOIN menu m ON m.id = mi.menu_id
          JOIN dish d ON d.id = mi.dish_id
         ORDER BY m.menu_date DESC, m.meal_type, mi.sort_order
    """, (("menu_date", "日期", 96, DATE), ("meal", "餐次", 66, TEXT),
          ("dish", "菜品", 140, TEXT), ("category", "分类", 84, TEXT),
          ("portions", "计划份数", 86, INT), ("window", "供应窗口", 130, TEXT),
          ("state", "状态", 70, TEXT))),

    ("销售明细", "每个餐次卖了多少份、单价多少", """
        SELECT s.sale_date AS sale_date,
               CASE s.meal_type WHEN 'breakfast' THEN '早餐' WHEN 'lunch' THEN '午餐'
                    WHEN 'dinner' THEN '晚餐' ELSE '加餐' END AS meal,
               s.dish_name AS dish, s.category AS category,
               s.portions AS portions, s.unit_price AS price, s.amount AS amount,
               COALESCE(s.channel, '') AS channel,
               COALESCE(s.operator, '') AS operator
          FROM sale_record s
         ORDER BY s.sale_date DESC, s.id DESC
    """, (("sale_date", "日期", 96, DATE), ("meal", "餐次", 66, TEXT),
          ("dish", "菜品", 140, TEXT), ("category", "分类", 84, TEXT),
          ("portions", "份数", 72, NUM), ("price", "单价", 80, MONEY),
          ("amount", "金额", 90, MONEY), ("channel", "渠道", 76, TEXT),
          ("operator", "经手人", 82, TEXT))),

    ("采购申请", "谁提的、要买什么、批了没有", """
        SELECT r.req_no AS req_no, r.req_date AS req_date,
               COALESCE(r.dept, '') AS dept, COALESCE(r.requester, '') AS requester,
               r.need_date AS need_date,
               CASE r.status WHEN 'draft' THEN '草稿' WHEN 'pending' THEN '待审批'
                    WHEN 'approved' THEN '已批准' WHEN 'rejected' THEN '已驳回'
                    ELSE r.status END AS state,
               r.total_amount AS amount, COALESCE(r.reason, '') AS reason,
               COALESCE(r.approver, '') AS approver
          FROM purchase_request r
         ORDER BY r.req_date DESC
    """, (("req_no", "申请单号", 120, TEXT), ("req_date", "申请日期", 96, DATE),
          ("dept", "申请部门", 96, TEXT), ("requester", "申请人", 82, TEXT),
          ("need_date", "需用日期", 96, DATE), ("state", "状态", 76, TEXT),
          ("amount", "金额", 92, MONEY), ("reason", "事由", 180, TEXT),
          ("approver", "审批人", 82, TEXT))),

    ("采购订单", "下了多少单、给谁、到了没有", """
        SELECT p.po_no AS po_no, COALESCE(s.name, '') AS supplier,
               p.order_date AS order_date, p.expect_date AS expect_date,
               CASE p.status WHEN 'draft' THEN '草稿' WHEN 'ordered' THEN '已下单'
                    WHEN 'partial' THEN '部分收货' WHEN 'received' THEN '已收货'
                    WHEN 'closed' THEN '已关闭' ELSE p.status END AS state,
               p.total_amount AS amount, COALESCE(p.buyer, '') AS buyer
          FROM purchase_order p
          LEFT JOIN supplier s ON s.id = p.supplier_id
         ORDER BY p.order_date DESC
    """, (("po_no", "订单号", 120, TEXT), ("supplier", "供应商", 160, TEXT),
          ("order_date", "下单日期", 96, DATE), ("expect_date", "预计到货", 96, DATE),
          ("state", "状态", 80, TEXT), ("amount", "金额", 92, MONEY),
          ("buyer", "采购员", 82, TEXT))),

    ("入库单", "收货验收记录：有没有索证、谁验的", """
        SELECT v.receive_no AS receive_no, v.receive_date AS receive_date,
               COALESCE(s.name, '') AS supplier,
               COALESCE(w.name, '') AS warehouse,
               v.total_amount AS amount,
               CASE v.cert_ok WHEN 1 THEN '已索证' ELSE '缺证' END AS cert,
               COALESCE(v.receiver, '') AS receiver,
               COALESCE(v.inspector, '') AS inspector
          FROM receiving v
          LEFT JOIN purchase_order p ON p.id = v.order_id
          LEFT JOIN supplier s ON s.id = p.supplier_id
          LEFT JOIN warehouse w ON w.id = v.warehouse_id
         ORDER BY v.receive_date DESC
    """, (("receive_no", "入库单号", 120, TEXT), ("receive_date", "入库日期", 96, DATE),
          ("supplier", "供应商", 160, TEXT), ("warehouse", "仓库", 96, TEXT),
          ("amount", "金额", 92, MONEY), ("cert", "索证情况", 80, TEXT),
          ("receiver", "收货人", 82, TEXT), ("inspector", "验收人", 82, TEXT))),

    ("供应商档案", "供货范围、联系方式、合同到期", """
        SELECT s.name AS name, COALESCE(s.category, '') AS category,
               COALESCE(s.contact, '') AS contact, COALESCE(s.phone, '') AS phone,
               COALESCE(s.credit_code, '') AS credit_code,
               COALESCE(s.contract_no, '') AS contract_no,
               COALESCE(s.contract_end, '') AS contract_end,
               COALESCE(s.rating, '') AS rating,
               CASE WHEN s.is_active = 1 THEN '合作中' ELSE '已停用' END AS state
          FROM supplier s
         ORDER BY s.category, s.name
    """, (("name", "供应商", 180, TEXT), ("category", "类别", 84, TEXT),
          ("contact", "联系人", 82, TEXT), ("phone", "电话", 116, TEXT),
          ("credit_code", "统一社会信用代码", 180, TEXT),
          ("contract_no", "合同号", 130, TEXT),
          ("contract_end", "合同到期", 96, DATE), ("rating", "评级", 60, TEXT),
          ("state", "状态", 70, TEXT))),

    ("供应商资质", "营业执照、许可证的有效期（到期自动进预警）", """
        SELECT s.name AS supplier, c.cert_type AS cert_type,
               COALESCE(c.cert_no, '') AS cert_no,
               c.issue_date AS issue_date, c.expire_date AS expire_date,
               CAST(julianday(c.expire_date) - julianday(date('now', 'localtime'))
                    AS INTEGER) AS days_left
          FROM supplier_cert c
          JOIN supplier s ON s.id = c.supplier_id
         ORDER BY c.expire_date
    """, (("supplier", "供应商", 180, TEXT), ("cert_type", "证件类型", 120, TEXT),
          ("cert_no", "证件编号", 160, TEXT), ("issue_date", "发证日期", 96, DATE),
          ("expire_date", "有效期至", 96, DATE), ("days_left", "剩余天数", 82, INT))),

    ("员工档案", "在册人员、岗位、工资基数", """
        SELECT e.emp_no AS emp_no, e.name AS name, COALESCE(e.gender, '') AS gender,
               COALESCE(e.phone, '') AS phone, COALESCE(e.dept, '') AS dept,
               COALESCE(e.position, '') AS position, e.hire_date AS hire_date,
               e.base_salary AS base, e.post_allow AS allow,
               e.insurance AS insurance,
               CASE e.status WHEN 'active' THEN '在职' WHEN 'left' THEN '离职'
                    ELSE e.status END AS state
          FROM employee e
         ORDER BY e.dept, e.emp_no
    """, (("emp_no", "工号", 84, TEXT), ("name", "姓名", 82, TEXT),
          ("gender", "性别", 56, TEXT), ("phone", "电话", 116, TEXT),
          ("dept", "部门", 110, TEXT), ("position", "岗位", 90, TEXT),
          ("hire_date", "入职日期", 96, DATE), ("base", "基本工资", 92, MONEY),
          ("allow", "岗位津贴", 92, MONEY), ("insurance", "社保个人部分", 108, MONEY),
          ("state", "状态", 60, TEXT))),

    ("健康证", "谁的有效期快到了（一天不差地算）", """
        SELECT e.emp_no AS emp_no, e.name AS name, COALESCE(e.dept, '') AS dept,
               COALESCE(h.cert_no, '') AS cert_no, h.issue_date AS issue_date,
               h.expire_date AS expire_date,
               CAST(julianday(h.expire_date) - julianday(date('now', 'localtime'))
                    AS INTEGER) AS days_left,
               CASE WHEN julianday(h.expire_date) < julianday(date('now', 'localtime'))
                         THEN '已过期'
                    WHEN julianday(h.expire_date) - julianday(date('now', 'localtime')) <= 30
                         THEN '30 天内到期' ELSE '有效' END AS state
          FROM health_cert h
          JOIN employee e ON e.id = h.employee_id
         ORDER BY h.expire_date
    """, (("emp_no", "工号", 84, TEXT), ("name", "姓名", 82, TEXT),
          ("dept", "部门", 110, TEXT), ("cert_no", "证件编号", 130, TEXT),
          ("issue_date", "发证日期", 96, DATE), ("expire_date", "有效期至", 96, DATE),
          ("days_left", "剩余天数", 82, INT), ("state", "状态", 96, TEXT))),

    ("排班记录", "每天谁上什么班、在哪个岗位", """
        SELECT s.work_date AS work_date, e.name AS name, COALESCE(e.dept, '') AS dept,
               s.shift AS shift, COALESCE(s.start_time, '') AS start_time,
               COALESCE(s.end_time, '') AS end_time, COALESCE(s.post, '') AS post
          FROM shift_record s
          JOIN employee e ON e.id = s.employee_id
         ORDER BY s.work_date DESC, e.emp_no
    """, (("work_date", "日期", 96, DATE), ("name", "姓名", 82, TEXT),
          ("dept", "部门", 110, TEXT), ("shift", "班次", 66, TEXT),
          ("start_time", "开始", 66, TEXT), ("end_time", "结束", 66, TEXT),
          ("post", "岗位", 90, TEXT))),

    ("工资表", "每月应发、实发与扣款明细", """
        SELECT p.month AS month, p.emp_name AS name, COALESCE(p.dept, '') AS dept,
               p.base_salary AS base, p.post_allow AS allow,
               p.overtime_pay AS overtime, p.bonus AS bonus,
               p.attendance_deduct AS attendance, p.insurance AS insurance,
               p.other_deduct AS other, p.gross AS gross, p.net AS net,
               p.work_days AS work_days, p.leave_days AS leave_days,
               CASE p.status WHEN 'draft' THEN '待发' WHEN 'paid' THEN '已发'
                    ELSE p.status END AS state
          FROM payroll_record p
         ORDER BY p.month DESC, p.emp_name
    """, (("month", "月份", 80, TEXT), ("name", "姓名", 82, TEXT),
          ("dept", "部门", 110, TEXT), ("base", "基本工资", 92, MONEY),
          ("allow", "岗位津贴", 92, MONEY), ("overtime", "加班费", 88, MONEY),
          ("bonus", "奖金", 80, MONEY), ("attendance", "考勤扣款", 92, MONEY),
          ("insurance", "社保", 80, MONEY), ("other", "其它扣款", 92, MONEY),
          ("gross", "应发", 88, MONEY), ("net", "实发", 88, MONEY),
          ("work_days", "出勤", 66, NUM), ("leave_days", "请假", 66, NUM),
          ("state", "状态", 60, TEXT))),

    ("收支流水", "每一笔支出（采购、工资、水电…）", """
        SELECT x.expense_date AS expense_date, x.category AS category,
               x.amount AS amount, COALESCE(x.payee, '') AS payee,
               COALESCE(x.method, '') AS method, COALESCE(x.note, '') AS note,
               COALESCE(x.source, '') AS source,
               COALESCE(x.operator, '') AS operator
          FROM expense_record x
         ORDER BY x.expense_date DESC, x.id DESC
    """, (("expense_date", "日期", 96, DATE), ("category", "类别", 110, TEXT),
          ("amount", "金额", 92, MONEY), ("payee", "收款方", 140, TEXT),
          ("method", "支付方式", 90, TEXT), ("note", "摘要", 200, TEXT),
          ("source", "来源", 80, TEXT), ("operator", "经办人", 82, TEXT))),

    ("留样记录", "每餐留了什么、留多久、谁销的（48 小时是硬要求）", """
        SELECT f.sample_date AS sample_date,
               CASE f.meal_type WHEN 'breakfast' THEN '早餐' WHEN 'lunch' THEN '午餐'
                    WHEN 'dinner' THEN '晚餐' ELSE '加餐' END AS meal,
               f.dish_name AS dish, f.qty AS qty, COALESCE(f.unit, '') AS unit,
               COALESCE(f.sample_time, '') AS sample_time,
               COALESCE(f.sampler, '') AS sampler,
               f.keep_hours AS keep_hours,
               COALESCE(f.destroy_at, '') AS destroy_at,
               COALESCE(f.destroyer, '') AS destroyer
          FROM food_sample f
         ORDER BY f.sample_date DESC, f.id
    """, (("sample_date", "日期", 96, DATE), ("meal", "餐次", 60, TEXT),
          ("dish", "菜品", 140, TEXT), ("qty", "留样量", 76, NUM),
          ("unit", "单位", 52, TEXT), ("sample_time", "留样时间", 130, TEXT),
          ("sampler", "留样人", 82, TEXT), ("keep_hours", "留存(小时)", 88, INT),
          ("destroy_at", "销毁时间", 130, TEXT), ("destroyer", "销毁人", 82, TEXT))),

    ("晨检记录", "每天上岗前的体温与健康状况", """
        SELECT c.check_date AS check_date, e.name AS name,
               COALESCE(e.dept, '') AS dept, c.temperature AS temperature,
               CASE c.hand_wound WHEN 1 THEN '有' ELSE '无' END AS wound,
               COALESCE(c.health_status, '') AS status,
               COALESCE(c.symptom, '') AS symptom,
               COALESCE(c.handler, '') AS handler
          FROM morning_check c
          JOIN employee e ON e.id = c.employee_id
         ORDER BY c.check_date DESC, e.emp_no
    """, (("check_date", "日期", 96, DATE), ("name", "姓名", 82, TEXT),
          ("dept", "部门", 110, TEXT), ("temperature", "体温", 70, NUM),
          ("wound", "手部伤口", 82, TEXT), ("status", "健康状况", 90, TEXT),
          ("symptom", "症状", 140, TEXT), ("handler", "处理人", 82, TEXT))),

    ("消毒记录", "餐具、操作台的消毒方式与时长", """
        SELECT d.kind AS kind, COALESCE(d.object_name, '') AS object_name,
               COALESCE(d.method, '') AS method,
               COALESCE(d.start_time, '') AS start_time,
               d.duration_min AS duration, COALESCE(d.temperature, '') AS temperature,
               COALESCE(d.operator, '') AS operator,
               COALESCE(d.result, '') AS result
          FROM food_disinfection d
         ORDER BY d.start_time DESC
    """, (("kind", "类别", 90, TEXT), ("object_name", "消毒对象", 160, TEXT),
          ("method", "方式", 130, TEXT), ("start_time", "开始时间", 130, TEXT),
          ("duration", "时长(分钟)", 90, INT), ("temperature", "温度", 70, TEXT),
          ("operator", "操作人", 82, TEXT), ("result", "结果", 90, TEXT))),

    ("餐厨废弃物", "每天剩了多少、谁收的（去向要能查）", """
        SELECT w.waste_date AS waste_date, COALESCE(w.category, '') AS category,
               w.weight AS weight, COALESCE(w.handler, '') AS handler,
               COALESCE(w.receiver, '') AS receiver, COALESCE(w.note, '') AS note
          FROM food_waste w
         ORDER BY w.waste_date DESC
    """, (("waste_date", "日期", 96, DATE), ("category", "类别", 110, TEXT),
          ("weight", "重量(kg)", 84, NUM), ("handler", "处理人", 82, TEXT),
          ("receiver", "回收单位", 160, TEXT), ("note", "备注", 160, TEXT))),

    ("添加剂使用", "食品添加剂的领用与限量（专柜专账）", """
        SELECT a.use_date AS use_date, a.name AS name,
               COALESCE(a.dish_name, '') AS dish, a.qty AS qty,
               COALESCE(a.unit, '') AS unit, COALESCE(a.limit_std, '') AS limit_std,
               COALESCE(a.operator, '') AS operator, COALESCE(a.note, '') AS note
          FROM food_additive a
         ORDER BY a.use_date DESC
    """, (("use_date", "日期", 96, DATE), ("name", "添加剂", 140, TEXT),
          ("dish", "用于菜品", 140, TEXT), ("qty", "用量", 76, NUM),
          ("unit", "单位", 52, TEXT), ("limit_std", "限量标准", 140, TEXT),
          ("operator", "领用人", 82, TEXT), ("note", "备注", 140, TEXT))),

    ("自查整改", "自查发现的问题、期限与整改结果", """
        SELECT c.check_date AS check_date, COALESCE(c.scope, '') AS scope,
               COALESCE(c.issue, '') AS issue, COALESCE(c.level, '') AS level,
               COALESCE(c.deadline, '') AS deadline,
               COALESCE(c.rectified_at, '') AS rectified_at,
               COALESCE(c.rectifier, '') AS rectifier, COALESCE(c.result, '') AS result
          FROM food_selfcheck c
         ORDER BY c.check_date DESC
    """, (("check_date", "检查日期", 96, DATE), ("scope", "范围", 110, TEXT),
          ("issue", "发现问题", 220, TEXT), ("level", "严重程度", 84, TEXT),
          ("deadline", "整改期限", 96, DATE), ("rectified_at", "整改时间", 110, TEXT),
          ("rectifier", "整改人", 82, TEXT), ("result", "结果", 120, TEXT))),

    ("售卖窗口", "12 个窗口的餐线、供餐时段与当班人数", """
        SELECT w.code AS code, w.name AS name,
               CASE w.line_type WHEN 'free' THEN '自由选餐' WHEN 'combo' THEN '套餐'
                    WHEN 'noodle' THEN '面档' WHEN 'snack' THEN '小吃'
                    WHEN 'soup' THEN '汤粥主食' WHEN 'halal' THEN '清真'
                    WHEN 'teacher' THEN '教师' WHEN 'takeout' THEN '打包'
                    ELSE w.line_type END AS line_type,
               w.open_from AS open_from, w.open_to AS open_to,
               (SELECT COUNT(*) FROM work_post p WHERE p.post_code = w.code) AS staff,
               CASE WHEN w.is_active = 1 THEN '启用' ELSE '停用' END AS state,
               COALESCE(w.note, '') AS note
          FROM canteen_window w
         ORDER BY w.code
    """, (("code", "编号", 66, TEXT), ("name", "窗口", 140, TEXT),
          ("line_type", "餐线", 90, TEXT), ("open_from", "开餐", 66, TEXT),
          ("open_to", "收餐", 66, TEXT), ("staff", "当班人数", 86, INT),
          ("state", "状态", 60, TEXT), ("note", "供应说明", 200, TEXT))),

    ("员工工位", "每个员工被安排在图上哪个位置（一人可多岗）", """
        SELECT e.emp_no AS emp_no, e.name AS name, COALESCE(e.position, '') AS position,
               p.post_code AS post_code,
               COALESCE(w.name, '') AS post_name, p.shift AS shift,
               COALESCE(p.note, '') AS note
          FROM work_post p
          JOIN employee e ON e.id = p.employee_id
          LEFT JOIN canteen_window w ON w.code = p.post_code
         ORDER BY e.emp_no, p.post_code
    """, (("emp_no", "工号", 84, TEXT), ("name", "姓名", 82, TEXT),
          ("position", "岗位", 90, TEXT), ("post_code", "位置编号", 82, TEXT),
          ("post_name", "位置名称", 140, TEXT), ("shift", "班次", 66, TEXT),
          ("note", "备注", 140, TEXT))),

    ("预警待办", "系统攒出来的待办：缺货、临期、证件、整改", """
        SELECT a.kind AS kind, a.level AS level, a.subject AS subject,
               a.message AS message, COALESCE(a.due_date, '') AS due_date,
               a.status AS status, COALESCE(a.handler, '') AS handler,
               COALESCE(a.created_at, '') AS created_at
          FROM alert a
         ORDER BY a.status, a.due_date
    """, (("kind", "类型", 96, TEXT), ("level", "级别", 66, TEXT),
          ("subject", "对象", 160, TEXT), ("message", "内容", 380, TEXT),
          ("due_date", "期限", 96, DATE), ("status", "状态", 76, TEXT),
          ("handler", "处理人", 82, TEXT), ("created_at", "生成时间", 130, TEXT))),

    ("部门与库房", "组织与仓储的基础档案", """
        SELECT '部门' AS kind, name AS name, COALESCE(note, '') AS note,
               CASE WHEN is_active = 1 THEN '启用' ELSE '停用' END AS state
          FROM department
        UNION ALL
        SELECT '库房' AS kind, name AS name, COALESCE(note, '') AS note,
               CASE WHEN is_active = 1 THEN '启用' ELSE '停用' END AS state
          FROM warehouse
         ORDER BY kind, name
    """, (("kind", "类别", 66, TEXT), ("name", "名称", 160, TEXT),
          ("note", "备注", 220, TEXT), ("state", "状态", 60, TEXT))),
)


def _rows(conn: sqlite3.Connection, sql: str) -> list[dict[str, Any]]:
    conn.row_factory = sqlite3.Row
    return [dict(row) for row in conn.execute(sql).fetchall()]


def _overview(conn: sqlite3.Connection, stamp: str) -> dict:
    """总览：这一份 Excel 里有什么，各自多少行 —— 打开先看这一页。"""
    counts = {}
    for name, _note, sql, _cols in SHEETS:
        try:
            counts[name] = len(_rows(conn, sql))
        except sqlite3.Error:
            counts[name] = 0
    rows = [{"sheet": name, "topic": note, "rows": counts.get(name, 0)}
            for name, note, _sql, _cols in SHEETS]
    total = sum(counts.values())
    return {
        "name": "数据总览",
        "columns": (("sheet", "工作表", 120, TEXT), ("topic", "这一页有什么", 520, TEXT),
                    ("rows", "行数", 80, INT)),
        "rows": rows,
        "totals": {"rows": total},
        "filter_text": (f"本工作簿共 {len(rows) + 1} 张工作表"
                        f"（本页 + {len(rows)} 张明细），合计 {total} 行数据"),
        "generated_at": stamp,
        "row_note": "",
        "note": "本工作簿是只读快照，改了不会写回系统；要恢复整库请用「备份整库」导出的 .db",
    }


def build(conn: sqlite3.Connection, stamp: str | None = None) -> list[dict]:
    """把整库摊成一组 sheet（结构跟报表一致，可直接交给 reports.write_xlsx）。"""
    stamp = stamp or dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    sheets = [_overview(conn, stamp)]
    for name, note, sql, columns in SHEETS:
        rows = _rows(conn, sql)
        sheets.append({
            "name": name,
            "columns": columns,
            "rows": rows,
            "totals": {},
            "filter_text": note,
            "generated_at": stamp,
            "note": note,
        })
    return sheets


def write_xlsx(conn: sqlite3.Connection, path: str | Path) -> Path:
    """导出整库 Excel。返回实际写入的路径。"""
    path = Path(path)
    sheets = build(conn)
    if all(not sheet["rows"] for sheet in sheets[1:]):
        raise ValueError("库里还没有业务数据，导出来只有表头")
    reports.write_xlsx(path, sheets)
    return path


def row_count(conn: sqlite3.Connection) -> int:
    """整库有多少行业务数据（给界面显示「本次导出 N 行」）。"""
    total = 0
    for _name, _note, sql, _cols in SHEETS:
        try:
            total += conn.execute(f"SELECT COUNT(*) FROM ({sql})").fetchone()[0]
        except sqlite3.Error:
            continue
    return total


def sheet_names() -> Sequence[str]:
    return ["数据总览"] + [name for name, _n, _s, _c in SHEETS]
