"""数据库：连接、PRAGMA、建表、迁移。

设计要点（全部落在数据文件本身，绕过界面也改不坏）：
  * WAL + 外键 + busy_timeout
  * 流水符号与类型一致性 CHECK；流水物理不可改、不可删（触发器）
  * 每个菜单至多一条 published —— 部分唯一索引
  * 菜单：餐次固定（早/午/晚）+ 自定义名称 + 标题；供餐日期可空（发布时确定）
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 8

# 部门：出库领用时的选择项，由管理员自行维护
DEPT_DDL = """
CREATE TABLE IF NOT EXISTS department (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  name       TEXT    NOT NULL UNIQUE,
  note       TEXT    NOT NULL DEFAULT '',
  is_active  INTEGER NOT NULL DEFAULT 1,
  created_at TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);
"""

# 菜单表单独成段：v3 迁移要按同样定义重建它
MENU_DDL = """
CREATE TABLE IF NOT EXISTS menu (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  menu_date  TEXT,
  meal_type  TEXT    NOT NULL CHECK (meal_type IN ('breakfast','lunch','dinner','snack')),
  meal_label TEXT    NOT NULL DEFAULT '',
  title      TEXT    NOT NULL DEFAULT '',
  status     TEXT    NOT NULL DEFAULT 'draft',
  created_by TEXT    NOT NULL DEFAULT 'admin',
  UNIQUE(menu_date, meal_type)
);
"""

DDL_HEAD = """
-- ---------- 库存域 ----------
CREATE TABLE IF NOT EXISTS ingredient (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  name            TEXT    NOT NULL UNIQUE,
  category        TEXT    NOT NULL DEFAULT '蔬菜',
  unit            TEXT    NOT NULL DEFAULT 'kg',
  safety_stock    REAL    NOT NULL DEFAULT 0,
  current_price   REAL    NOT NULL DEFAULT 0,
  shelf_life_days INTEGER NOT NULL DEFAULT 0,
  is_allergen     INTEGER NOT NULL DEFAULT 0,
  is_active       INTEGER NOT NULL DEFAULT 1,
  is_custom       INTEGER NOT NULL DEFAULT 0,
  created_at      TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS stock_batch (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  ingredient_id   INTEGER NOT NULL REFERENCES ingredient(id) ON DELETE RESTRICT,
  batch_no        TEXT    NOT NULL,
  quantity_in     REAL    NOT NULL CHECK (quantity_in > 0),
  remaining       REAL    NOT NULL CHECK (remaining >= 0),
  production_date TEXT,
  expire_date     TEXT,
  unit_price      REAL    NOT NULL DEFAULT 0,
  supplier        TEXT    NOT NULL DEFAULT '',
  created_at      TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_batch_fefo ON stock_batch(ingredient_id, expire_date);

CREATE TABLE IF NOT EXISTS stock_transaction (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  ingredient_id INTEGER NOT NULL REFERENCES ingredient(id) ON DELETE RESTRICT,
  batch_id      INTEGER REFERENCES stock_batch(id) ON DELETE RESTRICT,
  tx_type       TEXT    NOT NULL CHECK (tx_type IN ('in','out','waste','adjust','reversal')),
  quantity      REAL    NOT NULL CHECK (quantity <> 0),
  unit_price    REAL    NOT NULL DEFAULT 0,
  operator      TEXT    NOT NULL DEFAULT 'admin',
  occurred_at   TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
  note          TEXT    NOT NULL DEFAULT '',
  reversal_of   INTEGER REFERENCES stock_transaction(id),
  CHECK ((tx_type <> 'in'  OR quantity > 0)
     AND (tx_type <> 'out' OR quantity < 0)
     AND (tx_type <> 'waste' OR quantity < 0))
);
CREATE INDEX IF NOT EXISTS idx_tx_ledger ON stock_transaction(ingredient_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_tx_batch  ON stock_transaction(batch_id);

CREATE TRIGGER IF NOT EXISTS trg_tx_no_update BEFORE UPDATE ON stock_transaction
BEGIN SELECT RAISE(ABORT, '库存流水不可修改，请使用冲正'); END;

CREATE TRIGGER IF NOT EXISTS trg_tx_no_delete BEFORE DELETE ON stock_transaction
BEGIN SELECT RAISE(ABORT, '库存流水不可删除'); END;

-- ---------- 菜单域 ----------
CREATE TABLE IF NOT EXISTS dish (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  name          TEXT    NOT NULL,
  category      TEXT    NOT NULL DEFAULT '荤菜',
  image_path    TEXT    NOT NULL DEFAULT '',
  description   TEXT    NOT NULL DEFAULT '',
  cost_price    REAL    NOT NULL DEFAULT 0,
  sale_price    REAL    NOT NULL DEFAULT 0,
  allergen_tags TEXT    NOT NULL DEFAULT '',
  is_active     INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS recipe_item (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  dish_id       INTEGER NOT NULL REFERENCES dish(id) ON DELETE CASCADE,
  ingredient_id INTEGER NOT NULL REFERENCES ingredient(id) ON DELETE RESTRICT,
  net_weight    REAL    NOT NULL DEFAULT 0,
  yield_rate    REAL    NOT NULL DEFAULT 1,
  UNIQUE(dish_id, ingredient_id)
);
CREATE INDEX IF NOT EXISTS idx_recipe_dish ON recipe_item(dish_id);
"""

DDL_TAIL = """
CREATE TABLE IF NOT EXISTS menu_item (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  menu_id          INTEGER NOT NULL REFERENCES menu(id) ON DELETE CASCADE,
  dish_id          INTEGER NOT NULL REFERENCES dish(id) ON DELETE RESTRICT,
  sort_order       INTEGER NOT NULL DEFAULT 1,
  planned_portions INTEGER NOT NULL DEFAULT 0,
  remark           TEXT    NOT NULL DEFAULT '',
  UNIQUE(menu_id, sort_order)
);
CREATE INDEX IF NOT EXISTS idx_menu_item_menu ON menu_item(menu_id);

CREATE TABLE IF NOT EXISTS menu_version (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  menu_id      INTEGER NOT NULL REFERENCES menu(id) ON DELETE CASCADE,
  version_no   INTEGER NOT NULL,
  snapshot     TEXT    NOT NULL,
  status       TEXT    NOT NULL CHECK (status IN ('draft','published','archived')),
  published_at TEXT,
  published_by TEXT    NOT NULL DEFAULT '',
  change_note  TEXT    NOT NULL DEFAULT '',
  based_on     INTEGER,
  UNIQUE(menu_id, version_no)
);
CREATE UNIQUE INDEX IF NOT EXISTS uniq_published_per_menu
  ON menu_version(menu_id) WHERE status = 'published';
"""

# ---------------- 基础数据（需求文档模块一） ----------------
DDL_BASIS = """
CREATE TABLE IF NOT EXISTS dict_type (
  code      TEXT PRIMARY KEY,
  name      TEXT NOT NULL,
  note      TEXT NOT NULL DEFAULT '',
  is_system INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS dict_item (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  type_code  TEXT    NOT NULL REFERENCES dict_type(code) ON DELETE CASCADE,
  label      TEXT    NOT NULL,
  sort_order INTEGER NOT NULL DEFAULT 1,
  is_active  INTEGER NOT NULL DEFAULT 1,
  note       TEXT    NOT NULL DEFAULT '',
  UNIQUE(type_code, label)
);

-- 仓库 / 区域档口：既是库存位置维度，也是调拨的起止点
CREATE TABLE IF NOT EXISTS warehouse (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  name      TEXT    NOT NULL UNIQUE,
  kind      TEXT    NOT NULL DEFAULT '仓库' CHECK (kind IN ('仓库','区域档口')),
  note      TEXT    NOT NULL DEFAULT '',
  is_active INTEGER NOT NULL DEFAULT 1
);

-- 单位与换算：factor 表示 1 个 name = factor 个 base_unit
CREATE TABLE IF NOT EXISTS unit (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  name      TEXT    NOT NULL UNIQUE,
  base_unit TEXT    NOT NULL DEFAULT '',
  factor    REAL    NOT NULL DEFAULT 1 CHECK (factor > 0),
  note      TEXT    NOT NULL DEFAULT ''
);

-- 附件：证照、票据、图片统一登记，按 (owner_type, owner_id) 挂到业务对象
CREATE TABLE IF NOT EXISTS attachment (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  owner_type  TEXT    NOT NULL,
  owner_id    INTEGER NOT NULL,
  file_name   TEXT    NOT NULL,
  path        TEXT    NOT NULL,
  size_kb     REAL    NOT NULL DEFAULT 0,
  uploaded_by TEXT    NOT NULL DEFAULT '',
  uploaded_at TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_attach_owner ON attachment(owner_type, owner_id);
"""

# ---------------- 员工（模块三） ----------------
DDL_HR = """
CREATE TABLE IF NOT EXISTS employee (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  emp_no      TEXT    NOT NULL UNIQUE,
  name        TEXT    NOT NULL,
  gender      TEXT    NOT NULL DEFAULT '男' CHECK (gender IN ('男','女')),
  phone       TEXT    NOT NULL DEFAULT '',
  dept        TEXT    NOT NULL DEFAULT '',
  position    TEXT    NOT NULL DEFAULT '',
  hire_date   TEXT,
  leave_date  TEXT,
  status      TEXT    NOT NULL DEFAULT '在职'
                      CHECK (status IN ('在职','离岗','调岗','离职')),
  note        TEXT    NOT NULL DEFAULT '',
  created_at  TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS health_cert (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
  cert_no     TEXT    NOT NULL,
  issue_date  TEXT,
  expire_date TEXT    NOT NULL,
  issuer      TEXT    NOT NULL DEFAULT '',
  attachment  TEXT    NOT NULL DEFAULT '',
  note        TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_cert_expire ON health_cert(expire_date);

CREATE TABLE IF NOT EXISTS training_record (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
  title       TEXT    NOT NULL,
  train_date  TEXT    NOT NULL,
  hours       REAL    NOT NULL DEFAULT 0,
  trainer     TEXT    NOT NULL DEFAULT '',
  result      TEXT    NOT NULL DEFAULT '合格',
  note        TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS shift_record (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
  work_date   TEXT    NOT NULL,
  shift       TEXT    NOT NULL DEFAULT '早班'
                      CHECK (shift IN ('早班','中班','晚班','休息')),
  start_time  TEXT    NOT NULL DEFAULT '',
  end_time    TEXT    NOT NULL DEFAULT '',
  post        TEXT    NOT NULL DEFAULT '',
  note        TEXT    NOT NULL DEFAULT '',
  UNIQUE(employee_id, work_date, shift)
);

CREATE TABLE IF NOT EXISTS attendance_record (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
  work_date   TEXT    NOT NULL,
  status      TEXT    NOT NULL DEFAULT '正常'
                      CHECK (status IN ('正常','迟到','早退','缺勤','请假')),
  check_in    TEXT    NOT NULL DEFAULT '',
  check_out   TEXT    NOT NULL DEFAULT '',
  note        TEXT    NOT NULL DEFAULT '',
  UNIQUE(employee_id, work_date)
);

-- 晨检：体温、手部伤口、健康状况、异常处理（员工域与食安域共用）
CREATE TABLE IF NOT EXISTS morning_check (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  employee_id  INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
  check_date   TEXT    NOT NULL,
  temperature  REAL    NOT NULL DEFAULT 36.5,
  hand_wound   INTEGER NOT NULL DEFAULT 0,
  health_status TEXT   NOT NULL DEFAULT '正常',
  symptom      TEXT    NOT NULL DEFAULT '',
  handled      TEXT    NOT NULL DEFAULT '',
  handler      TEXT    NOT NULL DEFAULT '',
  note         TEXT    NOT NULL DEFAULT '',
  UNIQUE(employee_id, check_date)
);

CREATE TABLE IF NOT EXISTS employee_change (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
  change_type TEXT    NOT NULL
                      CHECK (change_type IN ('入职','调岗','离岗','复岗','离职')),
  change_date TEXT    NOT NULL,
  from_post   TEXT    NOT NULL DEFAULT '',
  to_post     TEXT    NOT NULL DEFAULT '',
  reason      TEXT    NOT NULL DEFAULT '',
  operator    TEXT    NOT NULL DEFAULT ''
);
"""

# ---------------- 供应商与采购（模块四） ----------------
DDL_SUPPLY = """
CREATE TABLE IF NOT EXISTS supplier (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  name           TEXT    NOT NULL UNIQUE,
  category       TEXT    NOT NULL DEFAULT '综合',
  contact        TEXT    NOT NULL DEFAULT '',
  phone          TEXT    NOT NULL DEFAULT '',
  address        TEXT    NOT NULL DEFAULT '',
  credit_code    TEXT    NOT NULL DEFAULT '',
  contract_no    TEXT    NOT NULL DEFAULT '',
  contract_start TEXT,
  contract_end   TEXT,
  rating         TEXT    NOT NULL DEFAULT '合格',
  is_active      INTEGER NOT NULL DEFAULT 1,
  note           TEXT    NOT NULL DEFAULT '',
  created_at     TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS supplier_cert (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  supplier_id INTEGER NOT NULL REFERENCES supplier(id) ON DELETE CASCADE,
  cert_type   TEXT    NOT NULL DEFAULT '营业执照',
  cert_no     TEXT    NOT NULL DEFAULT '',
  issue_date  TEXT,
  expire_date TEXT    NOT NULL,
  attachment  TEXT    NOT NULL DEFAULT '',
  note        TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_supcert_expire ON supplier_cert(expire_date);

CREATE TABLE IF NOT EXISTS supplier_price (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  supplier_id   INTEGER NOT NULL REFERENCES supplier(id) ON DELETE CASCADE,
  ingredient_id INTEGER NOT NULL REFERENCES ingredient(id) ON DELETE CASCADE,
  price         REAL    NOT NULL CHECK (price >= 0),
  quote_date    TEXT    NOT NULL,
  note          TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS supplier_review (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  supplier_id  INTEGER NOT NULL REFERENCES supplier(id) ON DELETE CASCADE,
  review_date  TEXT    NOT NULL,
  quality      INTEGER NOT NULL DEFAULT 4 CHECK (quality BETWEEN 1 AND 5),
  delivery     INTEGER NOT NULL DEFAULT 4 CHECK (delivery BETWEEN 1 AND 5),
  service      INTEGER NOT NULL DEFAULT 4 CHECK (service BETWEEN 1 AND 5),
  conclusion   TEXT    NOT NULL DEFAULT '继续合作',
  reviewer     TEXT    NOT NULL DEFAULT '',
  note         TEXT    NOT NULL DEFAULT ''
);

-- 采购申请 → 审批 → 订单 → 收货 → 查验 → 退货
CREATE TABLE IF NOT EXISTS purchase_request (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  req_no       TEXT    NOT NULL UNIQUE,
  req_date     TEXT    NOT NULL,
  dept         TEXT    NOT NULL DEFAULT '',
  requester    TEXT    NOT NULL DEFAULT '',
  need_date    TEXT,
  status       TEXT    NOT NULL DEFAULT '待审批'
                       CHECK (status IN ('草稿','待审批','已批准','已驳回','已下单','已关闭')),
  reason       TEXT    NOT NULL DEFAULT '',
  approver     TEXT    NOT NULL DEFAULT '',
  approved_at  TEXT,
  approve_note TEXT    NOT NULL DEFAULT '',
  total_amount REAL    NOT NULL DEFAULT 0,
  created_at   TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS purchase_request_item (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  request_id    INTEGER NOT NULL REFERENCES purchase_request(id) ON DELETE CASCADE,
  ingredient_id INTEGER NOT NULL REFERENCES ingredient(id) ON DELETE RESTRICT,
  qty           REAL    NOT NULL CHECK (qty > 0),
  unit_price    REAL    NOT NULL DEFAULT 0,
  note          TEXT    NOT NULL DEFAULT '',
  UNIQUE(request_id, ingredient_id)
);

CREATE TABLE IF NOT EXISTS purchase_order (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  po_no        TEXT    NOT NULL UNIQUE,
  supplier_id  INTEGER NOT NULL REFERENCES supplier(id) ON DELETE RESTRICT,
  request_id   INTEGER REFERENCES purchase_request(id) ON DELETE SET NULL,
  order_date   TEXT    NOT NULL,
  expect_date  TEXT,
  status       TEXT    NOT NULL DEFAULT '待收货'
                       CHECK (status IN ('待收货','部分收货','已完成','已取消')),
  total_amount REAL    NOT NULL DEFAULT 0,
  buyer        TEXT    NOT NULL DEFAULT '',
  note         TEXT    NOT NULL DEFAULT '',
  created_at   TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS purchase_order_item (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  order_id      INTEGER NOT NULL REFERENCES purchase_order(id) ON DELETE CASCADE,
  ingredient_id INTEGER NOT NULL REFERENCES ingredient(id) ON DELETE RESTRICT,
  qty           REAL    NOT NULL CHECK (qty > 0),
  received_qty  REAL    NOT NULL DEFAULT 0 CHECK (received_qty >= 0),
  unit_price    REAL    NOT NULL DEFAULT 0,
  note          TEXT    NOT NULL DEFAULT '',
  UNIQUE(order_id, ingredient_id)
);

CREATE TABLE IF NOT EXISTS receiving (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  receive_no    TEXT    NOT NULL UNIQUE,
  order_id      INTEGER REFERENCES purchase_order(id) ON DELETE SET NULL,
  receive_date  TEXT    NOT NULL,
  warehouse_id  INTEGER REFERENCES warehouse(id) ON DELETE SET NULL,
  receiver      TEXT    NOT NULL DEFAULT '',
  inspector     TEXT    NOT NULL DEFAULT '',
  status        TEXT    NOT NULL DEFAULT '已入库' CHECK (status IN ('已入库','已退货')),
  total_amount  REAL    NOT NULL DEFAULT 0,
  cert_ok       INTEGER NOT NULL DEFAULT 1,
  bill_no       TEXT    NOT NULL DEFAULT '',
  note          TEXT    NOT NULL DEFAULT '',
  created_at    TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS receiving_item (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  receiving_id  INTEGER NOT NULL REFERENCES receiving(id) ON DELETE CASCADE,
  order_item_id INTEGER REFERENCES purchase_order_item(id) ON DELETE SET NULL,
  ingredient_id INTEGER NOT NULL REFERENCES ingredient(id) ON DELETE RESTRICT,
  qty           REAL    NOT NULL CHECK (qty > 0),
  unit_price    REAL    NOT NULL DEFAULT 0,
  batch_id      INTEGER REFERENCES stock_batch(id) ON DELETE SET NULL,
  production_date TEXT,
  expire_date     TEXT,
  ok            INTEGER NOT NULL DEFAULT 1,
  note          TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS purchase_return (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  return_no     TEXT    NOT NULL UNIQUE,
  receiving_id  INTEGER REFERENCES receiving(id) ON DELETE SET NULL,
  supplier_id   INTEGER REFERENCES supplier(id) ON DELETE SET NULL,
  return_date   TEXT    NOT NULL,
  ingredient_id INTEGER NOT NULL REFERENCES ingredient(id) ON DELETE RESTRICT,
  batch_id      INTEGER REFERENCES stock_batch(id) ON DELETE SET NULL,
  qty           REAL    NOT NULL CHECK (qty > 0),
  amount        REAL    NOT NULL DEFAULT 0,
  reason        TEXT    NOT NULL DEFAULT '',
  handler       TEXT    NOT NULL DEFAULT '',
  created_at    TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);
"""

# ---------------- 食品安全（模块六） ----------------
DDL_FOOD = """
CREATE TABLE IF NOT EXISTS food_sample (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  sample_date TEXT    NOT NULL,
  meal_type   TEXT    NOT NULL DEFAULT 'lunch',
  dish_id     INTEGER REFERENCES dish(id) ON DELETE SET NULL,
  dish_name   TEXT    NOT NULL,
  sample_time TEXT    NOT NULL DEFAULT '',
  qty         REAL    NOT NULL DEFAULT 125,
  unit        TEXT    NOT NULL DEFAULT 'g',
  sampler     TEXT    NOT NULL DEFAULT '',
  keep_hours  INTEGER NOT NULL DEFAULT 48,
  destroy_at  TEXT    NOT NULL DEFAULT '',
  destroyer   TEXT    NOT NULL DEFAULT '',
  note        TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sample_date ON food_sample(sample_date);

CREATE TABLE IF NOT EXISTS food_disinfection (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  kind          TEXT    NOT NULL DEFAULT '餐具' CHECK (kind IN ('餐具','场所','工器具')),
  object_name   TEXT    NOT NULL DEFAULT '',
  method        TEXT    NOT NULL DEFAULT '热力消毒',
  start_time    TEXT    NOT NULL,
  duration_min  INTEGER NOT NULL DEFAULT 30,
  temperature   REAL    NOT NULL DEFAULT 0,
  operator      TEXT    NOT NULL DEFAULT '',
  result        TEXT    NOT NULL DEFAULT '合格',
  note          TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_disinfect_time ON food_disinfection(start_time);

CREATE TABLE IF NOT EXISTS food_waste (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  waste_date TEXT    NOT NULL,
  category   TEXT    NOT NULL DEFAULT '餐厨垃圾'
                     CHECK (category IN ('餐厨垃圾','废弃油脂','其他')),
  weight     REAL    NOT NULL DEFAULT 0,
  handler    TEXT    NOT NULL DEFAULT '',
  receiver   TEXT    NOT NULL DEFAULT '',
  note       TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS food_additive (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  use_date    TEXT    NOT NULL,
  name        TEXT    NOT NULL,
  dish_name   TEXT    NOT NULL DEFAULT '',
  qty         REAL    NOT NULL DEFAULT 0,
  unit        TEXT    NOT NULL DEFAULT 'g',
  limit_std   TEXT    NOT NULL DEFAULT '',
  operator    TEXT    NOT NULL DEFAULT '',
  note        TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS food_companion (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  meal_date  TEXT    NOT NULL,
  meal_type  TEXT    NOT NULL DEFAULT 'lunch',
  companion  TEXT    NOT NULL,
  dept       TEXT    NOT NULL DEFAULT '',
  feedback   TEXT    NOT NULL DEFAULT '',
  score      INTEGER NOT NULL DEFAULT 5 CHECK (score BETWEEN 1 AND 5),
  note       TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS food_selfcheck (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  check_date   TEXT    NOT NULL,
  scope        TEXT    NOT NULL DEFAULT '后厨',
  issue        TEXT    NOT NULL,
  level        TEXT    NOT NULL DEFAULT '一般',
  deadline     TEXT,
  rectified_at TEXT    NOT NULL DEFAULT '',
  rectifier    TEXT    NOT NULL DEFAULT '',
  result       TEXT    NOT NULL DEFAULT '待整改'
                       CHECK (result IN ('待整改','已整改','已闭环')),
  note         TEXT    NOT NULL DEFAULT ''
);
"""

# ---------------- 系统管理（模块八） ----------------
DDL_SYS = """
CREATE TABLE IF NOT EXISTS role (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  code      TEXT    NOT NULL UNIQUE,
  name      TEXT    NOT NULL,
  perms     TEXT    NOT NULL DEFAULT '[]',
  note      TEXT    NOT NULL DEFAULT '',
  is_system INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS app_user (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  username      TEXT    NOT NULL UNIQUE,
  display_name  TEXT    NOT NULL DEFAULT '',
  password_hash TEXT    NOT NULL DEFAULT '',
  salt          TEXT    NOT NULL DEFAULT '',
  role_id       INTEGER REFERENCES role(id) ON DELETE SET NULL,
  employee_id   INTEGER REFERENCES employee(id) ON DELETE SET NULL,
  is_active     INTEGER NOT NULL DEFAULT 1,
  last_login_at TEXT    NOT NULL DEFAULT '',
  created_at    TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS audit_log (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  at       TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
  operator TEXT    NOT NULL DEFAULT '',
  module   TEXT    NOT NULL DEFAULT '',
  action   TEXT    NOT NULL DEFAULT '',
  target   TEXT    NOT NULL DEFAULT '',
  detail   TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_audit_at ON audit_log(at);

CREATE TABLE IF NOT EXISTS login_log (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  at       TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
  username TEXT    NOT NULL DEFAULT '',
  result   TEXT    NOT NULL DEFAULT '成功',
  note     TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS notice (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  title        TEXT    NOT NULL,
  body         TEXT    NOT NULL DEFAULT '',
  level        TEXT    NOT NULL DEFAULT '普通',
  publisher    TEXT    NOT NULL DEFAULT '',
  published_at TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
  is_active    INTEGER NOT NULL DEFAULT 1
);

-- 统一预警池：定时任务把健康证/资质/保质期/低库存/逾期整改等汇总到这里
CREATE TABLE IF NOT EXISTS alert (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  kind       TEXT    NOT NULL,
  level      TEXT    NOT NULL DEFAULT '警告',
  subject    TEXT    NOT NULL DEFAULT '',
  message    TEXT    NOT NULL DEFAULT '',
  due_date   TEXT,
  status     TEXT    NOT NULL DEFAULT '待处理',
  ref_type   TEXT    NOT NULL DEFAULT '',
  ref_id     INTEGER NOT NULL DEFAULT 0,
  created_at TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
  handled_at TEXT    NOT NULL DEFAULT '',
  handler    TEXT    NOT NULL DEFAULT '',
  UNIQUE(kind, ref_type, ref_id)
);
CREATE INDEX IF NOT EXISTS idx_alert_status ON alert(status, kind);

CREATE TABLE IF NOT EXISTS scheduled_task (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  code        TEXT    NOT NULL UNIQUE,
  name        TEXT    NOT NULL,
  interval_min INTEGER NOT NULL DEFAULT 30,
  last_run_at TEXT    NOT NULL DEFAULT '',
  last_result TEXT    NOT NULL DEFAULT '',
  is_active   INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS print_template (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  code     TEXT    NOT NULL UNIQUE,
  title    TEXT    NOT NULL,
  subtitle TEXT    NOT NULL DEFAULT '',
  footer   TEXT    NOT NULL DEFAULT '',
  is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS setting (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL DEFAULT ''
);
"""

# ---------------- 收支与工资 ----------------
# 食堂的钱只有两条线：卖出去的（收入）和花出去的（支出）。
# 工资单独立成表，因为要按月按人算应发/扣款/实发，且发放时要能回写一条支出。
DDL_FINANCE = """
-- 营业收入：一行 = 某天某餐次某渠道的一笔收入，可精确到菜品，也可只记餐次总额
CREATE TABLE IF NOT EXISTS sale_record (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  sale_date  TEXT    NOT NULL,
  meal_type  TEXT    NOT NULL DEFAULT 'lunch'
                     CHECK (meal_type IN ('breakfast','lunch','dinner','snack')),
  dish_id    INTEGER REFERENCES dish(id) ON DELETE SET NULL,
  dish_name  TEXT    NOT NULL DEFAULT '',
  category   TEXT    NOT NULL DEFAULT '',
  portions   INTEGER NOT NULL DEFAULT 0 CHECK (portions >= 0),
  unit_price REAL    NOT NULL DEFAULT 0 CHECK (unit_price >= 0),
  amount     REAL    NOT NULL DEFAULT 0 CHECK (amount >= 0),
  channel    TEXT    NOT NULL DEFAULT '刷卡'
                     CHECK (channel IN ('刷卡','现金','补贴','包餐')),
  operator   TEXT    NOT NULL DEFAULT '',
  note       TEXT    NOT NULL DEFAULT '',
  created_at TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_sale_date ON sale_record(sale_date, meal_type);
CREATE INDEX IF NOT EXISTS idx_sale_dish ON sale_record(dish_id);

-- 支出：食材采购、水电燃气、维修、低值易耗等；工资发放也回写一条
CREATE TABLE IF NOT EXISTS expense_record (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  expense_date TEXT    NOT NULL,
  category     TEXT    NOT NULL DEFAULT '其他',
  amount       REAL    NOT NULL CHECK (amount > 0),
  payee        TEXT    NOT NULL DEFAULT '',
  method       TEXT    NOT NULL DEFAULT '转账',
  note         TEXT    NOT NULL DEFAULT '',
  source       TEXT    NOT NULL DEFAULT '手工'
                       CHECK (source IN ('手工','采购自动','工资发放')),
  ref_type     TEXT    NOT NULL DEFAULT '',
  ref_id       INTEGER,
  operator     TEXT    NOT NULL DEFAULT '',
  created_at   TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_expense_date ON expense_record(expense_date, category);

-- 工资单：同一个月同一人只有一份，重复生成只更新未发放的那份
CREATE TABLE IF NOT EXISTS payroll_record (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  month             TEXT    NOT NULL,
  employee_id       INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
  emp_name          TEXT    NOT NULL DEFAULT '',
  dept              TEXT    NOT NULL DEFAULT '',
  base_salary       REAL    NOT NULL DEFAULT 0,
  post_allow        REAL    NOT NULL DEFAULT 0,
  overtime_pay      REAL    NOT NULL DEFAULT 0,
  bonus             REAL    NOT NULL DEFAULT 0,
  attendance_deduct REAL    NOT NULL DEFAULT 0,
  insurance         REAL    NOT NULL DEFAULT 0,
  other_deduct      REAL    NOT NULL DEFAULT 0,
  gross             REAL    NOT NULL DEFAULT 0,
  net               REAL    NOT NULL DEFAULT 0,
  work_days         REAL    NOT NULL DEFAULT 0,
  leave_days        REAL    NOT NULL DEFAULT 0,
  absent_days       REAL    NOT NULL DEFAULT 0,
  status            TEXT    NOT NULL DEFAULT '待发'
                            CHECK (status IN ('待发','已发')),
  paid_at           TEXT    NOT NULL DEFAULT '',
  operator          TEXT    NOT NULL DEFAULT '',
  note              TEXT    NOT NULL DEFAULT '',
  created_at        TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
  UNIQUE(month, employee_id)
);
CREATE INDEX IF NOT EXISTS idx_payroll_month ON payroll_record(month, status);
"""

# 食堂布局：售卖窗口（可改名/改类型/停用）+ 员工工位（谁在哪个窗口或后厨区域）
# 平面图的墙、桌椅、灶台这类几何是「设计」，写在 ui/pages/layout.py 常量里；
# 这里只存会变的东西：窗口叫什么、是什么餐线、开几点、谁站这儿。
DDL_LAYOUT = """
CREATE TABLE IF NOT EXISTS canteen_window (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  code        TEXT    NOT NULL UNIQUE,
  name        TEXT    NOT NULL,
  line_type   TEXT    NOT NULL DEFAULT 'free'
                      CHECK (line_type IN ('free','combo','noodle','snack',
                                           'soup','halal','teacher','takeout')),
  open_from   TEXT    NOT NULL DEFAULT '',
  open_to     TEXT    NOT NULL DEFAULT '',
  is_active   INTEGER NOT NULL DEFAULT 1,
  note        TEXT    NOT NULL DEFAULT '',
  sort        INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS work_post (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
  post_code   TEXT    NOT NULL,
  shift       TEXT    NOT NULL DEFAULT '全部',
  note        TEXT    NOT NULL DEFAULT '',
  UNIQUE(employee_id, post_code)
);
CREATE INDEX IF NOT EXISTS idx_work_post_post ON work_post(post_code);
"""

DDL = (DDL_HEAD + MENU_DDL + DDL_TAIL + DEPT_DDL
       + DDL_BASIS + DDL_HR + DDL_SUPPLY + DDL_FOOD + DDL_SYS
       + DDL_FINANCE + DDL_LAYOUT)


# 老库升级用：只补索引，不动已有表
INDEXES = """
CREATE INDEX IF NOT EXISTS idx_tx_batch      ON stock_transaction(batch_id);
CREATE INDEX IF NOT EXISTS idx_recipe_dish   ON recipe_item(dish_id);
CREATE INDEX IF NOT EXISTS idx_menu_item_menu ON menu_item(menu_id);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    """建立连接并强制关键 PRAGMA。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode = WAL")
    cur.execute("PRAGMA synchronous = NORMAL")
    cur.execute("PRAGMA foreign_keys = ON")
    cur.execute("PRAGMA busy_timeout = 5000")
    cur.close()
    return conn


def migrate(conn: sqlite3.Connection) -> bool:
    """按 user_version 建库或逐级升级。返回是否发生了变更。"""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version >= SCHEMA_VERSION:
        _ensure_columns(conn)          # 版本号达标也要自愈：列可能因中断而缺失
        return False
    if version == 0:
        conn.executescript(DDL)
    else:
        _upgrade(conn, version)
    _ensure_columns(conn)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()
    return True


def _ensure_columns(conn: sqlite3.Connection) -> None:
    """自愈式补列：与版本号解耦，缺什么补什么，重复执行无副作用。"""
    _add_column(conn, "ingredient", "is_custom", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "ingredient", "spec", "TEXT NOT NULL DEFAULT ''")
    # 食材过敏原标签：菜品过敏原由配料表汇总而来，源头在这里
    _add_column(conn, "ingredient", "allergen_tags", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "menu", "meal_label", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "menu", "title", "TEXT NOT NULL DEFAULT ''")
    # 菜品档案补齐：口味、荤素、营养信息
    _add_column(conn, "dish", "taste", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "dish", "nutrition", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "dish", "is_meaty", "INTEGER NOT NULL DEFAULT 1")
    # 批次补仓库维度与供应商外键（原 supplier 文本列继续保留做快照）
    _add_column(conn, "stock_batch", "warehouse_id", "INTEGER NOT NULL DEFAULT 1")
    _add_column(conn, "stock_batch", "supplier_id", "INTEGER")
    # 流水补单据关联：收货单 / 退货单 / 调拨单 都能反查
    _add_column(conn, "stock_transaction", "ref_type", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "stock_transaction", "ref_id", "INTEGER")
    # 员工薪资：工资表按这三项自动算应发，缺省 0 表示该员工不参与工资表
    _add_column(conn, "employee", "base_salary", "REAL NOT NULL DEFAULT 0")
    _add_column(conn, "employee", "post_allow", "REAL NOT NULL DEFAULT 0")
    _add_column(conn, "employee", "insurance", "REAL NOT NULL DEFAULT 0")


def _upgrade(conn: sqlite3.Connection, from_version: int) -> None:
    if from_version < 2:
        conn.executescript(INDEXES)
    if from_version < 3:
        _upgrade_menu_v3(conn)
    if from_version < 5:
        conn.executescript(DEPT_DDL)
    if from_version < 6:
        conn.executescript(DDL)          # IF NOT EXISTS：只补新表，已有表原样保留
        _upgrade_menu_v6(conn)
    if from_version < 7:
        conn.executescript(DDL_FINANCE)  # 收支 / 支出 / 工资三张新表
    if from_version < 8:
        conn.executescript(DDL_LAYOUT)   # 食堂布局：窗口 + 员工工位
    # v4：is_custom 由 _ensure_columns 统一补齐（幂等）


def _add_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    """幂等加列：SQLite 没有 ADD COLUMN IF NOT EXISTS。"""
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in existing:
        with conn:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _upgrade_menu_v3(conn: sqlite3.Connection) -> None:
    """菜单表重建：日期可空 + 自定义名称 + 标题。

    SQLite 不能 ALTER COLUMN 去掉 NOT NULL，只能重建表；外键先关后开。
    """
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        with conn:
            conn.execute(MENU_DDL.replace("CREATE TABLE IF NOT EXISTS menu",
                                          "CREATE TABLE menu_v3", 1))
            conn.execute("""
                INSERT INTO menu_v3(id, menu_date, meal_type, meal_label, title,
                                    status, created_by)
                SELECT id, menu_date, meal_type, '', '', status, created_by FROM menu
            """)
            conn.execute("DROP TABLE menu")
            conn.execute("ALTER TABLE menu_v3 RENAME TO menu")
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _upgrade_menu_v6(conn: sqlite3.Connection) -> None:
    """餐次枚举扩到「加餐」：CHECK 约束改不了，只能按同样定义重建菜单表。

    子表 menu_item / menu_version 的外键指向 menu(id)，重建前后表名一致，
    引用不受影响；关外键是为了 DROP 时不级联删掉明细。
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'menu'"
    ).fetchone()
    if row is None or "snack" in (row[0] or ""):
        return
    columns = [r[1] for r in conn.execute("PRAGMA table_info(menu)")]
    names = ", ".join(columns)
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        with conn:
            conn.execute(MENU_DDL.replace("CREATE TABLE IF NOT EXISTS menu",
                                          "CREATE TABLE menu_v6", 1))
            conn.execute(f"INSERT INTO menu_v6({names}) SELECT {names} FROM menu")
            conn.execute("DROP TABLE menu")
            conn.execute("ALTER TABLE menu_v6 RENAME TO menu")
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
