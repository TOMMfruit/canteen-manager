"""种子数据：常见市面配料 + 演示菜品与库存。

每一步独立判断，老库也能逐项补齐，不覆盖用户已有数据。
"""
from __future__ import annotations

from datetime import date, timedelta

from core import repo
from core.services import catalog, inventory

# 目录数据（配料 / 菜品 / 配料表）放在 catalog_data.py，这里只负责灌库
from core.services.catalog_data import DISHES, INGREDIENTS, RECIPES  # noqa: E402


def seed(conn) -> bool:
    """幂等：缺什么补什么。返回是否写入了数据。"""
    wrote = _ensure_basis(conn)          # 仓库/单位/字典/参数/角色/账号
    wrote = _ensure_departments(conn) or wrote
    wrote = _ensure_ingredients(conn) or wrote
    wrote = _ensure_stock(conn) or wrote
    wrote = _ensure_dishes(conn) or wrote
    wrote = _ensure_recipes(conn) or wrote
    wrote = _ensure_menu(conn) or wrote
    wrote = _ensure_suppliers(conn) or wrote
    wrote = _ensure_employees(conn) or wrote
    # 食堂布局：12 个售卖窗口 + 按岗位给在岗员工配工位（只补空缺，不覆盖人工调整）
    try:
        from core.services import layout as layout_service
        laid = layout_service.ensure_defaults(conn, "seed")
        wrote = wrote or bool(laid["created"] or laid["links"])
    except Exception:
        pass
    wrote = _ensure_purchase(conn) or wrote
    wrote = _ensure_food(conn) or wrote
    wrote = _ensure_finance(conn) or wrote
    # 已有进货归户：让供应商档案能看到「这家送过哪些货」。
    # 只在还没有任何报价时跑一次，避免每次启动都重写一遍审计。
    try:
        from core.services import supply as supply_service
        if not repo.one(conn, "SELECT 1 AS x FROM supplier_price LIMIT 1"):
            supply_service.sync_supplier_ingredients(conn, "seed")
    except Exception:
        pass
    # 档案补全：规格与过敏原按规则填，手工维护过的字段不动
    try:
        prof = catalog.backfill_profiles(conn, "seed")
        wrote = wrote or bool(prof["spec"] or prof["allergen"] or prof["dish"])
    except Exception:
        pass
    try:
        from core.services import alerts
        alerts.refresh(conn, "seed")
    except Exception:
        pass
    return wrote


# ---------------------------------------------------------------- 基础数据
WAREHOUSES = [("主仓", "仓库", "常温存放米面粮油与调料"),
              ("冷藏库", "仓库", "0-8℃ 蔬菜、肉类、蛋奶"),
              ("冷冻库", "仓库", "-18℃ 冻品与水产品"),
              ("干货库", "仓库", "干货、粉丝、木耳"),
              ("后厨档口", "区域档口", "领用出库去向")]

UNITS = [("kg", "kg", 1, "基本计量单位"), ("g", "kg", 0.001, "1 kg = 1000 g"),
         ("斤", "kg", 0.5, "1 斤 = 0.5 kg"), ("箱", "kg", 10, "按 10kg 折算"),
         ("袋", "kg", 5, "按 5kg 折算"), ("桶", "kg", 20, "按 20kg 折算"),
         ("瓶", "kg", 1, "按 1kg 折算"), ("个", "个", 1, "计件")]

DICTS = [("ingredient_category", "食材分类", "食材台账的分类下拉"),
         ("dish_category", "菜品分类", "菜品库的分类下拉"),
         ("supplier_category", "供货类别", "供应商供货范围"),
         ("waste_category", "废弃物类别", "餐厨垃圾 / 废弃油脂"),
         ("check_scope", "自查范围", "自查整改的检查范围")]

DICT_ITEMS = {
    "ingredient_category": ["蔬菜", "肉类", "水产", "蛋奶", "米面粮油", "调料",
                            "豆制品", "干货", "冷冻食品"],
    "dish_category": ["荤菜", "素菜", "半荤", "主食", "汤羹", "面点", "早点",
                      "凉菜"],
    "supplier_category": ["综合", "蔬菜", "肉类", "水产", "蛋奶", "米面粮油",
                          "调料", "豆制品", "干货"],
    "waste_category": ["餐厨垃圾", "废弃油脂", "其他"],
    "check_scope": ["后厨", "库房", "洗消间", "就餐区", "从业人员"],
}

SETTINGS = [("school_name", "阳光中学"),
            ("canteen_name", "第一食堂"),
            ("keep_hours", "48"),
            ("alert_days", "30")]

ROLES = [
    ("admin", "系统管理员", ["all"], "全部权限，含账号与参数维护", 1),
    ("manager", "食堂管理员", [code for code, _ in (
        ("dashboard", ""), ("layout", ""), ("inventory", ""), ("dishes", ""),
        ("menus", ""), ("purchase", ""), ("finance", ""), ("hr", ""),
        ("food", ""), ("reports", ""), ("basis", ""), ("departments", ""),
        ("health", ""))],
     "业务全流程，不含系统管理", 1),
    ("cashier", "收银与工资", ["dashboard", "finance", "reports"],
     "登记营业与支出、做工资表", 0),
    ("purchaser", "采购员", ["dashboard", "inventory", "purchase", "reports",
                             "basis"], "采购与供应商、库存查询", 0),
    ("keeper", "库管员", ["dashboard", "inventory", "reports", "basis", "health"],
     "收货入库、出库与盘点", 0),
    ("staff", "普通员工", ["dashboard"], "只看仪表板", 0),
]

PRINT_TEMPLATES = [
    ("ledger", "库存台账", "校园餐厅 · 食材出入库台账", "制表人：            审核人："),
    ("purchase", "采购台账", "校园餐厅 · 采购与验收台账", "采购员：            验收人："),
    ("sample", "留样记录", "校园餐厅 · 食品留样记录表", "留样人：            检查人："),
    ("disinfection", "消毒记录", "校园餐厅 · 餐饮具消毒记录表", "操作人：            检查人："),
    ("selfcheck", "自查整改", "校园餐厅 · 食品安全自查整改记录", "检查人：            负责人："),
]


def _ensure_basis(conn) -> bool:
    from core.data import basis
    from core.services import auth
    wrote = False

    existing = {r["name"] for r in repo.all_(conn, "SELECT name FROM warehouse")}
    missing = [w for w in WAREHOUSES if w[0] not in existing]
    if missing:
        with conn:
            for name, kind, note in missing:
                conn.execute("INSERT INTO warehouse(name, kind, note) VALUES (?,?,?)",
                             (name, kind, note))
        wrote = True

    if not repo.one(conn, "SELECT id FROM unit LIMIT 1"):
        with conn:
            for name, base, factor, note in UNITS:
                conn.execute("INSERT INTO unit(name, base_unit, factor, note) "
                             "VALUES (?,?,?,?)", (name, base, factor, note))
        wrote = True

    # 字典类型与字典项都逐个补齐：老库升级后新增的分类（半荤 / 早点 / 水果）
    # 要能出现在下拉里；先保证父行在，再补子项，否则外键会拦住。
    existing_types = {r["code"] for r in repo.all_(conn, "SELECT code FROM dict_type")}
    missing_types = [d for d in DICTS if d[0] not in existing_types]
    if missing_types:
        with conn:
            for code, name, note in missing_types:
                basis.insert_dict_type(conn, code, name, note, is_system=1)
        wrote = True

    existing_items = {(r["type_code"], r["label"]) for r in repo.all_(
        conn, "SELECT type_code, label FROM dict_item")}
    missing_items = [(code, index, label)
                     for code, labels in DICT_ITEMS.items()
                     for index, label in enumerate(labels, start=1)
                     if (code, label) not in existing_items]
    if missing_items:
        with conn:
            for code, order, label in missing_items:
                conn.execute("INSERT INTO dict_item(type_code, label, sort_order) "
                             "VALUES (?,?,?)", (code, label, order))
        wrote = True

    for key, value in SETTINGS:
        if not basis.get_setting(conn, key):
            with conn:
                basis.set_setting(conn, key, value)
            wrote = True

    if not repo.one(conn, "SELECT id FROM role LIMIT 1"):
        with conn:
            for code, name, perms, note, is_system in ROLES:
                conn.execute(
                    "INSERT INTO role(code, name, perms, note, is_system) "
                    "VALUES (?,?,?,?,?)",
                    (code, name, __import__("json").dumps(perms, ensure_ascii=False),
                     note, is_system))
        wrote = True

    # 新增页面后，已有的系统角色不会自动获得新权限码 —— 这里只补不删，
    # 用户自己调过的角色（is_system = 0）不动。
    wrote = _ensure_role_perms(conn) or wrote

    if not repo.one(conn, "SELECT id FROM app_user LIMIT 1"):
        role = repo.one(conn, "SELECT id FROM role WHERE code = 'admin'")
        auth.create_user(conn, {
            "username": "admin", "display_name": "系统管理员",
            "role_id": int(role["id"]) if role else 1, "password": "admin123",
        }, "seed")
        wrote = True

    if not repo.one(conn, "SELECT id FROM scheduled_task LIMIT 1"):
        with conn:
            conn.execute("INSERT INTO scheduled_task(code, name, interval_min) "
                         "VALUES ('alert','预警扫描',30)")
        wrote = True

    if not repo.one(conn, "SELECT id FROM print_template LIMIT 1"):
        with conn:
            for code, title, subtitle, footer in PRINT_TEMPLATES:
                conn.execute(
                    "INSERT INTO print_template(code, title, subtitle, footer) "
                    "VALUES (?,?,?,?)", (code, title, subtitle, footer))
        wrote = True
    return wrote


# ---------------------------------------------------------------- 供应商
SUPPLIERS = [
    # 名称, 类别, 联系人, 电话, 评级, 合同起, 合同止
    ("鲜达蔬菜配送有限公司", "蔬菜", "王海", "13800001111", "优秀", "-300", "180"),
    ("正阳肉联食品厂", "肉类", "李建国", "13900002222", "合格", "-200", "60"),
    ("海丰水产商行", "水产", "陈志强", "13700003333", "合格", "-150", "25"),
    ("金穗粮油有限公司", "米面粮油", "赵敏", "13600004444", "优秀", "-400", "300"),
]

SUPPLIER_CERTS = {
    "鲜达蔬菜配送有限公司": [("营业执照", "91440101MA1", "-300", "500"),
                             ("食品经营许可证", "JY1440101001", "-300", "120")],
    "正阳肉联食品厂": [("营业执照", "91440101MA2", "-200", "600"),
                       ("食品生产许可证", "SC101440100", "-200", "20"),
                       ("检疫证明", "JY202611001", "-10", "5")],
    "海丰水产商行": [("营业执照", "91440101MA3", "-150", "400"),
                     ("食品经营许可证", "JY1440101003", "-150", "-3")],
    "金穗粮油有限公司": [("营业执照", "91440101MA4", "-400", "900"),
                         ("食品经营许可证", "JY1440101004", "-400", "180")],
}


def _day(offset: int) -> str:
    return (date.today() + timedelta(days=offset)).isoformat()


def _ensure_suppliers(conn) -> bool:
    wrote = False
    ids: dict[str, int] = {}
    for name, cat, contact, phone, rating, start, end in SUPPLIERS:
        row = repo.one(conn, "SELECT id FROM supplier WHERE name = ?", (name,))
        if row is None:
            with conn:
                cur = conn.execute("""
                    INSERT INTO supplier(name, category, contact, phone, rating,
                                         contract_no, contract_start, contract_end,
                                         address, credit_code)
                    VALUES (?,?,?,?,?,?,?,?,?,?)
                """, (name, cat, contact, phone, rating,
                      f"HT-{date.today().year}-{abs(hash(name)) % 900 + 100}",
                      _day(int(start)), _day(int(end)),
                      "本市食品产业园", "91440101XXXXXXXXXX"))
                ids[name] = int(cur.lastrowid)
            wrote = True
        else:
            ids[name] = int(row["id"])

    for name, certs in SUPPLIER_CERTS.items():
        supplier_id = ids.get(name)
        if not supplier_id:
            continue
        for cert_type, cert_no, issue, expire in certs:
            if repo.one(conn, "SELECT id FROM supplier_cert WHERE supplier_id = ? "
                              "AND cert_type = ?", (supplier_id, cert_type)):
                continue
            with conn:
                conn.execute("""
                    INSERT INTO supplier_cert(supplier_id, cert_type, cert_no,
                                              issue_date, expire_date, note)
                    VALUES (?,?,?,?,?,?)
                """, (supplier_id, cert_type, cert_no, _day(int(issue)),
                      _day(int(expire)), "市场监督管理局核发"))
            wrote = True
    return wrote


# ---------------------------------------------------------------- 员工
EMPLOYEES = [
    # 工号, 姓名, 性别, 部门, 岗位, 电话, 健康证到期偏移, 证书号
    ("C001", "张伟", "男", "后厨一班", "厨师长", "13510000001", 200, "JK2026001"),
    ("C002", "李娜", "女", "后厨一班", "厨师", "13510000002", 25, "JK2026002"),
    ("C003", "王强", "男", "后厨二班", "切配", "13510000003", 120, "JK2026003"),
    ("C004", "刘敏", "女", "面点间", "面点", "13510000004", -5, "JK2025004"),
    ("C005", "陈刚", "男", "洗消间", "洗消", "13510000005", 300, "JK2026005"),
    ("C006", "赵丽", "女", "库房", "库管", "13510000006", 60, "JK2026006"),
    ("C007", "孙浩", "男", "后厨二班", "打荷", "13510000007", None, ""),
    ("C008", "周静", "女", "后厨一班", "食品安全员", "13510000008", 15, "JK2026008"),
]

TRAININGS = [("食品安全操作规范", "-30", 2.0), ("餐具清洗消毒流程", "-20", 1.5),
             ("食物中毒应急处置", "-10", 2.0)]

# 工号 → (基本工资, 岗位津贴, 社保个人部分)；没有的按岗位档次给一个常见值
SALARIES = {
    "C001": (6200, 800, 620),
    "C002": (4800, 500, 480),
    "C003": (4200, 300, 420),
    "C004": (4000, 300, 400),
    "C005": (3600, 200, 360),
    "C006": (3800, 200, 380),
    "C007": (3400, 200, 340),
    "C008": (5000, 600, 500),
}


def _ensure_employees(conn) -> bool:
    from core.services import records
    wrote = False
    ids: dict[str, int] = {}
    for emp_no, name, gender, dept, position, phone, cert_days, cert_no in EMPLOYEES:
        row = repo.one(conn, "SELECT id FROM employee WHERE emp_no = ?", (emp_no,))
        if row is None:
            with conn:
                cur = conn.execute("""
                    INSERT INTO employee(emp_no, name, gender, dept, position,
                                         phone, hire_date, status)
                    VALUES (?,?,?,?,?,?,?, '在职')
                """, (emp_no, name, gender, dept, position, phone, _day(-400)))
                emp_id = int(cur.lastrowid)
            wrote = True
        else:
            emp_id = int(row["id"])
        ids[emp_no] = emp_id

        pay = SALARIES.get(emp_no)
        if pay and not repo.one(
                conn, "SELECT 1 FROM employee WHERE id = ? AND base_salary > 0",
                (emp_id,)):
            with conn:
                conn.execute("""
                    UPDATE employee SET base_salary = ?, post_allow = ?, insurance = ?
                    WHERE id = ?
                """, (pay[0], pay[1], pay[2], emp_id))
            wrote = True

        if cert_days is not None and not repo.one(
                conn, "SELECT id FROM health_cert WHERE employee_id = ?", (emp_id,)):
            records.save(conn, "cert", {
                "cert_no": cert_no, "issue_date": _day(-365),
                "expire_date": _day(int(cert_days)), "issuer": "市疾病预防控制中心",
            }, "seed", parent_id=emp_id)
            wrote = True

        if not repo.one(conn, "SELECT id FROM training_record WHERE employee_id = ?",
                        (emp_id,)):
            for title, when, hours in TRAININGS:
                records.save(conn, "training", {
                    "title": title, "train_date": _day(int(when)), "hours": hours,
                    "trainer": "周静", "result": "合格",
                }, "seed", parent_id=emp_id)
            wrote = True

    # 今日排班 + 晨检 + 考勤
    today = date.today().isoformat()
    for emp_no, name, gender, dept, position, phone, cert_days, cert_no in EMPLOYEES:
        emp_id = ids[emp_no]
        if not repo.one(conn, "SELECT id FROM shift_record WHERE employee_id = ? "
                              "AND work_date = ?", (emp_id, today)):
            shift = "早班" if position in ("厨师长", "切配", "面点") else "中班"
            records.save(conn, "shift", {
                "work_date": today, "shift": shift,
                "start_time": "06:30" if shift == "早班" else "09:00",
                "end_time": "14:30" if shift == "早班" else "17:30",
                "post": position,
            }, "seed", parent_id=emp_id)
            wrote = True
        # 留两个人今天没晨检，方便演示「应检未检」
        if emp_no not in ("C007", "C008") and not repo.one(
                conn, "SELECT id FROM morning_check WHERE employee_id = ? "
                      "AND check_date = ?", (emp_id, today)):
            records.save(conn, "check", {
                "check_date": today, "temperature": 36.5, "hand_wound": 0,
                "health_status": "正常", "handler": "周静",
            }, "seed", parent_id=emp_id)
            wrote = True
    return wrote


# ---------------------------------------------------------------- 采购
def _ensure_purchase(conn) -> bool:
    from core.services import supply as supply_service
    if repo.one(conn, "SELECT id FROM purchase_order LIMIT 1"):
        return False

    suppliers = {r["name"]: int(r["id"])
                 for r in repo.all_(conn, "SELECT id, name FROM supplier")}
    ingredients = {r["name"]: int(r["id"])
                   for r in repo.all_(conn, "SELECT id, name FROM ingredient")}

    def gid(name: str) -> int:
        return ingredients[name]

    wrote = False
    # 1) 已批准的申请
    try:
        request_id = supply_service.create_request(conn, {
            "req_date": _day(-2), "dept": "后厨一班", "requester": "张伟",
            "need_date": _day(1), "reason": "下周菜单备料，猪肉与蔬菜库存偏低",
        }, [{"ingredient_id": gid("猪肉"), "qty": 15, "unit_price": 24.0},
            {"ingredient_id": gid("番茄"), "qty": 20, "unit_price": 5.4},
            {"ingredient_id": gid("土豆"), "qty": 30, "unit_price": 2.6}],
            "seed", submit=True)
        supply_service.approve_request(conn, request_id, True, "同意采购", "seed")
        wrote = True
    except Exception:
        request_id = None

    # 2) 由申请生成订单（待收货）
    try:
        if request_id:
            supply_service.create_order_from_request(
                conn, request_id, suppliers["鲜达蔬菜配送有限公司"], _day(1), "seed")
            wrote = True
    except Exception:
        pass

    # 3) 一张已完成订单 + 收货入库（演示收货与批次）
    try:
        order_id = supply_service.create_order(conn, {
            "supplier_id": suppliers["正阳肉联食品厂"], "order_date": _day(-3),
            "expect_date": _day(-1), "buyer": "赵丽", "note": "周内补货",
        }, [{"ingredient_id": gid("猪肉"), "qty": 10, "unit_price": 24.0},
            {"ingredient_id": gid("鸡腿"), "qty": 12, "unit_price": 16.0}], "seed")
        items = repo.all_(conn, "SELECT * FROM purchase_order_item WHERE order_id = ?",
                          (order_id,))
        supply_service.receive(conn, order_id, {
            "receive_date": _day(-1), "receiver": "赵丽", "inspector": "周静",
            "bill_no": "FP20261101", "cert_ok": 1, "note": "证照齐全，验收合格",
        }, [{"order_item_id": int(i["id"]), "qty": float(i["qty"]),
             "unit_price": float(i["unit_price"]),
             "production_date": _day(-3), "expire_date": _day(2), "ok": 1}
            for i in items], "seed")
        wrote = True
    except Exception:
        pass
    return wrote


# ---------------------------------------------------------------- 食安
def _ensure_food(conn) -> bool:
    from core.services import food as food_service, records
    today = date.today().isoformat()
    if repo.one(conn, "SELECT id FROM food_sample LIMIT 1"):
        return False
    wrote = False

    # 留样：按最近一份有日期的菜单生成
    menu = repo.one(conn, """
        SELECT id FROM menu WHERE menu_date IS NOT NULL AND menu_date <> ''
        ORDER BY menu_date DESC LIMIT 1
    """)
    if menu:
        try:
            food_service.create_samples_for_menu(conn, int(menu["id"]), "seed", "刘敏")
            wrote = True
        except Exception:
            pass

    # 没有菜单菜谱时手工补两条，保证台账不为空
    if not repo.one(conn, "SELECT id FROM food_sample LIMIT 1"):
        for dish in ("番茄炒蛋", "青椒肉丝"):
            records.save(conn, "sample", {
                "sample_date": today, "meal_type": "lunch", "dish_name": dish,
                "sample_time": f"{today} 12:00", "qty": 125, "unit": "g",
                "sampler": "刘敏", "keep_hours": 48,
            }, "seed")
            wrote = True

    for kind, name, method, temp, operator in (
            ("餐具", "餐盘 / 碗 / 勺", "热力消毒", 100, "陈刚"),
            ("场所", "后厨操作台", "含氯消毒液擦拭", 25, "王强"),
            ("工器具", "刀具与砧板", "热力消毒", 100, "陈刚")):
        records.save(conn, "disinfection", {
            "kind": kind, "object_name": name, "method": method,
            "start_time": f"{today} 08:30", "duration_min": 30,
            "temperature": temp, "operator": operator, "result": "合格",
        }, "seed")

    records.save(conn, "waste", {
        "waste_date": today, "category": "餐厨垃圾", "weight": 32.5,
        "handler": "陈刚", "receiver": "市环卫餐厨垃圾收运中心",
    }, "seed")
    records.save(conn, "waste", {
        "waste_date": _day(-1), "category": "废弃油脂", "weight": 4.2,
        "handler": "陈刚", "receiver": "绿源废弃油脂回收有限公司",
    }, "seed")

    records.save(conn, "additive", {
        "use_date": today, "name": "碳酸氢钠（小苏打）", "dish_name": "面点",
        "qty": 0.15, "unit": "kg", "limit_std": "按生产需要适量使用（GB 2760）",
        "operator": "刘敏",
    }, "seed")

    records.save(conn, "companion", {
        "meal_date": today, "meal_type": "lunch", "companion": "李副校长",
        "dept": "校办", "score": 5, "feedback": "菜品温度合适，建议增加绿叶菜",
    }, "seed")
    records.save(conn, "companion", {
        "meal_date": _day(-1), "meal_type": "lunch", "companion": "家长代表 王女士",
        "dept": "家委会", "score": 4, "feedback": "荤菜分量足，汤偏咸，已反馈后厨",
    }, "seed")

    records.save(conn, "selfcheck", {
        "check_date": _day(-3), "scope": "后厨", "issue": "留样冰箱温度记录缺失两天",
        "level": "一般", "deadline": _day(-1), "result": "待整改",
    }, "seed")
    records.save(conn, "selfcheck", {
        "check_date": _day(-10), "scope": "库房", "issue": "部分干货未离墙存放",
        "level": "一般", "deadline": _day(-5), "rectified_at": _day(-6) + " 10:00",
        "rectifier": "赵丽", "result": "已闭环",
    }, "seed")
    return True



DEFAULT_DEPARTMENTS = [
    ("后厨一班", "热菜与主食"),
    ("后厨二班", "切配与凉菜"),
    ("面点间", "面食与早点"),
    ("洗消间", "餐具清洗"),
    ("库房", "收货与保管"),
]


def _ensure_departments(conn) -> bool:
    if repo.count_departments(conn):
        return False
    with conn:
        for name, note in DEFAULT_DEPARTMENTS:
            repo.insert_department(conn, name, note)
    return True


def _ensure_ingredients(conn) -> bool:
    existing = {r["name"] for r in repo.all_(conn, "SELECT name FROM ingredient")}
    missing = [row for row in INGREDIENTS if row[0] not in existing]
    if not missing:
        return False
    with conn:
        for name, cat, unit, safety, price, shelf in missing:
            repo.insert_ingredient(
                conn, name=name, category=cat, unit=unit, safety_stock=safety,
                current_price=price, shelf_life_days=shelf,
                is_allergen=1 if name in ("鸡蛋", "虾仁", "牛奶") else 0)
    return True


def _ensure_stock(conn) -> bool:
    """给还没有任何批次的食材铺一份期初库存（含新加的常见配料）。"""
    ids = {r["name"]: int(r["id"]) for r in repo.all_(conn, "SELECT id, name FROM ingredient")}
    today = date.today()
    demo = [
        ("胡萝卜", 10, 3.20), ("土豆", 40, 2.60), ("番茄", 6, 5.40),
        ("青椒", 8, 6.00), ("白菜", 15, 2.40), ("鸡蛋", 20, 9.80),
        ("大米", 200, 5.10), ("面粉", 40, 4.60), ("大豆油", 25, 10.80),
        ("猪肉", 8, 24.00), ("牛肉", 6, 78.00), ("虾仁", 4, 68.00),
        ("食盐", 5, 2.50), ("酱油", 6, 8.00),
    ]
    stocked = False
    for name, qty, price in demo:
        if name in ids and not repo.one(
                conn, "SELECT id FROM stock_batch WHERE ingredient_id = ? LIMIT 1",
                (ids[name],)):
            inventory.stock_in(
                conn, ids[name], qty, unit_price=price, supplier="开学首批",
                production_date=(today - timedelta(days=2)).isoformat(),
                operator="seed", note="初始化演示库存")
            stocked = True

    # 其余配料：按安全库存的 1.2 倍铺期初，避免满屏「缺货」
    for row in repo.list_ingredients(conn):
        if row["batch_sum"]:
            continue
        target = max(round(float(row["safety_stock"]) * 1.2, 2), 1.0)
        inventory.stock_in(
            conn, int(row["id"]), target, unit_price=float(row["current_price"]),
            supplier="期初盘点", production_date=(today - timedelta(days=1)).isoformat(),
            operator="seed", note="期初库存")
        stocked = True
    return stocked


def _ensure_dishes(conn) -> bool:
    existing = {r["name"] for r in repo.all_(conn, "SELECT name FROM dish")}
    missing = [d for d in DISHES if d[0] not in existing]
    if not missing:
        return False
    with conn:
        for name, cat, price, allergen, desc in missing:
            dish_id = repo.insert_dish(conn, name, cat, price)
            conn.execute(
                "UPDATE dish SET allergen_tags = ?, description = ? WHERE id = ?",
                (allergen, desc, dish_id))
    return True


def _ensure_recipes(conn) -> bool:
    """为演示菜品补配料表，并回写单份成本。"""
    ing = {r["name"]: int(r["id"]) for r in repo.all_(conn, "SELECT id, name FROM ingredient")}
    wrote = False
    for dish in repo.list_dishes_full(conn):
        if repo.list_recipe(conn, int(dish["id"])):
            continue                      # 已维护过，不覆盖用户编辑
        for name, net, rate in RECIPES.get(dish["name"], []):
            if name in ing:
                try:
                    catalog.add_item(conn, int(dish["id"]), ing[name], net, rate)
                    wrote = True
                except Exception:
                    continue
    return wrote


def _ensure_menu(conn) -> bool:
    if repo.one(conn, "SELECT id FROM menu LIMIT 1"):
        return False
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    menu_id = repo.insert_menu(conn, "lunch", tomorrow, "午餐", "明日午餐",
                               "seed")
    # 只拿一顿午餐该有的量：主食 1 道 + 荤 2 + 半荤 1 + 素 2 + 汤 1，
    # 菜品库有七十多道，全塞进一张菜单既不合逻辑也会把食材需求算爆。
    plan = (("主食", 1, 320), ("荤菜", 2, 180), ("半荤", 1, 200),
            ("素菜", 2, 240), ("汤羹", 1, 300))
    picked: list[tuple[int, int]] = []
    with conn:
        for category, need, portions in plan:
            rows = [d for d in repo.list_dishes_full(conn)
                    if d["category"] == category][:need]
            picked += [(int(d["id"]), portions) for d in rows]
        for dish_id, portions in picked:
            repo.add_menu_item(conn, menu_id, dish_id, portions)
    return bool(picked)


# ---------------------------------------------------------------- 收支与工资
FINANCE_DAYS = 45
MEAL_MIX = (("breakfast", 4, 55, 110), ("lunch", 6, 90, 190),
            ("dinner", 5, 70, 150))
CHANNEL_WEIGHTS = (("刷卡", 8), ("现金", 1), ("补贴", 1), ("包餐", 0.6))


def _ensure_finance(conn) -> bool:
    """灌 45 天营业与支出流水，并生成上月（已发）与本月（待发）工资表。

    全部用固定随机种子生成，同一天重复跑结果一致 —— 演示数据要可复现，
    不能每次点一下数字就跳。
    """
    import random

    from core.data import finance as fin
    from core.services import finance as finance_service

    wrote = False
    has_sales = bool(conn.execute("SELECT 1 FROM sale_record LIMIT 1").fetchone())
    generated = not has_sales

    if not has_sales:
        dishes = [dict(r) for r in conn.execute("""
            SELECT d.id, d.name, d.category, d.sale_price FROM dish d
            WHERE d.is_active = 1 AND d.sale_price > 0
              AND EXISTS (SELECT 1 FROM recipe_item r WHERE r.dish_id = d.id)
            ORDER BY d.id
        """).fetchall()]
        if dishes:
            # 留几道「从没卖过」的菜，滞销清单和动销率才有东西可看
            unsold = {int(d["id"]) for i, d in enumerate(dishes) if i % 19 == 3}
            sellable = [d for d in dishes if int(d["id"]) not in unsold]
            total_w = sum(w for _c, w in CHANNEL_WEIGHTS)
            today = date.today()
            with conn:
                for back in range(FINANCE_DAYS, -1, -1):
                    day = (today - timedelta(days=back)).isoformat()
                    rnd = random.Random(f"canteen-{day}")
                    for meal, picks, low, high in MEAL_MIX:
                        pool = rnd.sample(sellable, min(picks, len(sellable)))
                        for dish in pool:
                            portions = rnd.randint(low, high)
                            # 销量高的菜品更常被扫到：按份数给一点客流波动
                            portions = int(portions * rnd.uniform(0.75, 1.25))
                            price = float(dish["sale_price"])
                            roll = rnd.uniform(0, total_w)
                            channel = "刷卡"
                            for name, weight in CHANNEL_WEIGHTS:
                                roll -= weight
                                if roll <= 0:
                                    channel = name
                                    break
                            fin.insert_sale(conn, {
                                "sale_date": day, "meal_type": meal,
                                "dish_id": int(dish["id"]),
                                "dish_name": str(dish["name"]),
                                "category": str(dish["category"]),
                                "portions": portions,
                                "unit_price": round(price, 2),
                                "amount": round(portions * price, 2),
                                "channel": channel, "operator": "seed",
                                "note": ""})
                wrote = True

    # 日常支出：水电燃气天天有，低值易耗与清洁消杀按周，维修偶发
    if not conn.execute("""
            SELECT 1 FROM expense_record WHERE source = '手工' LIMIT 1
    """).fetchone():
        rnd = random.Random("canteen-expense")
        today = date.today()
        with conn:
            for back in range(FINANCE_DAYS, -1, -1):
                day = (today - timedelta(days=back)).isoformat()
                weekday = (today - timedelta(days=back)).weekday()
                fin.insert_expense(conn, {
                    "expense_date": day, "category": "水电燃气",
                    "amount": round(rnd.uniform(160, 320), 2), "payee": "市供电供水公司",
                    "method": "转账", "note": "按日摊销", "source": "手工",
                    "ref_type": "", "ref_id": None, "operator": "seed"})
                if weekday == 1:
                    fin.insert_expense(conn, {
                        "expense_date": day, "category": "低值易耗",
                        "amount": round(rnd.uniform(80, 220), 2), "payee": "餐厨用品店",
                        "method": "现金", "note": "一次性手套、保鲜膜等",
                        "source": "手工", "ref_type": "", "ref_id": None,
                        "operator": "seed"})
                if weekday == 4:
                    fin.insert_expense(conn, {
                        "expense_date": day, "category": "清洁消杀",
                        "amount": round(rnd.uniform(120, 260), 2), "payee": "洁卫服务部",
                        "method": "转账", "note": "后厨与就餐区消杀",
                        "source": "手工", "ref_type": "", "ref_id": None,
                        "operator": "seed"})
                if back == 12:
                    fin.insert_expense(conn, {
                        "expense_date": day, "category": "设备维修",
                        "amount": 480.0, "payee": "厨具维修站",
                        "method": "转账", "note": "蒸箱温控更换",
                        "source": "手工", "ref_type": "", "ref_id": None,
                        "operator": "seed"})
            wrote = True

    # 采购收货补记「食材采购」支出 —— 老库升级后一次补齐才对得上账
    res = finance_service.backfill_purchase_expense(conn, "seed")
    wrote = wrote or bool(res["count"])

    # 演示数据：收货单只覆盖少数几天，其余日子按当天营业额的 32%~38% 补食材采购，
    # 成本率才接近真实食堂（约三成五），不会出现「毛利率 88%」这种假数
    if generated:
        gap = conn.execute("""
            SELECT s.sale_date AS day, ROUND(SUM(s.amount), 2) AS income
            FROM sale_record s
            WHERE NOT EXISTS (SELECT 1 FROM expense_record e
                              WHERE e.expense_date = s.sale_date
                                AND e.category = '食材采购')
            GROUP BY s.sale_date ORDER BY s.sale_date
        """).fetchall()
        rnd = random.Random("canteen-food")
        with conn:
            for row in gap:
                ratio = rnd.uniform(0.32, 0.38)
                fin.insert_expense(conn, {
                    "expense_date": row["day"], "category": "食材采购",
                    "amount": round(float(row["income"]) * ratio, 2),
                    "payee": "农贸批发市场", "method": "转账",
                    "note": "按日采购（演示数据）", "source": "手工",
                    "ref_type": "", "ref_id": None, "operator": "seed"})
        wrote = wrote or bool(gap)

    # 工资表：上月发过（带一条支出），本月待发
    if not conn.execute("SELECT 1 FROM payroll_record LIMIT 1").fetchone():
        today = date.today()
        last_month_day = today.replace(day=1) - timedelta(days=1)
        last_month = last_month_day.strftime("%Y-%m")
        cur_month = today.strftime("%Y-%m")
        with conn:
            finance_service.generate_payroll(conn, last_month, "seed",
                                             std_days=22, overwrite=True)
        try:
            finance_service.pay_month(conn, last_month, "seed",
                                      pay_date=last_month_day.isoformat())
        except Exception:
            pass
        with conn:
            finance_service.generate_payroll(conn, cur_month, "seed",
                                             std_days=22, overwrite=True)
        wrote = True
    return wrote


def _ensure_role_perms(conn) -> bool:
    """系统角色的权限码按 ROLES 补齐（幂等，只加不删）。

    老库的角色是一年前写进去的，新加的页面（比如「食堂布局」）不会自动出现；
    这里拿标准定义对一遍，缺哪个补哪个。用户自建角色（is_system = 0）不动，
    已经手工去掉的权限也不会被强行加回来 —— 只有标准定义里有、库里没有的才补。
    """
    import json
    wanted = {code: perms for code, _name, perms, _note, is_system in ROLES
              if is_system}
    changed = False
    for code, target in wanted.items():
        row = repo.one(conn, "SELECT id, perms FROM role WHERE code = ?", (code,))
        if row is None:
            continue
        try:
            perms = json.loads(row["perms"] or "[]")
        except Exception:
            perms = []
        if "all" in perms or "all" in target:
            continue
        missing = [item for item in target if item not in perms]
        if not missing:
            continue
        with conn:
            conn.execute("UPDATE role SET perms = ? WHERE id = ?",
                         (json.dumps(perms + missing, ensure_ascii=False),
                          int(row["id"])))
        changed = True
    return changed
