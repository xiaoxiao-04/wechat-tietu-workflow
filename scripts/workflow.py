"""本地配置与发布台账，不访问网络。"""
import argparse
import sys
import json
import os
import re
import sqlite3
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parents[1]
HOME = Path(os.getenv("WECHAT_TIETU_ZH_HOME") or "~/.wechat-tietu-zh").expanduser().resolve()
CFG = HOME / "config.json"
EXAMPLE = ROOT / "templates/config.example.json"
FLOW = {
    "备稿中": "已备稿",
    "已备稿": "上传中 状态未知",
    "上传中": "已存草稿 提交中 状态未知 失败",
    "已存草稿": "提交中 状态未知",
    "提交中": "待扫码 审核中 已发布 状态未知 失败",
    "待扫码": "审核中 已发布 状态未知 失败",
    "审核中": "已发布 状态未知 失败",
    "状态未知": "已存草稿 审核中 已发布 失败",
    "失败": "已备稿",
    "已发布": "",
}


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def validate(c):
    defaults = json.loads(EXAMPLE.read_text(encoding="utf8"))
    check(type(c) is dict and c.keys() == defaults.keys(), "配置字段与模板不匹配")
    for key, value in defaults.items():
        check(type(c[key]) is type(value), key + " 类型错误")
    for key, folder in (("内容赛道", "presets"), ("图片风格", "styles")):
        check(c[key] in {p.stem for p in (ROOT / folder).glob("*.md")}, key)
        if c[key] == "自定义":
            field = "自定义赛道" if key == "内容赛道" else "自定义风格"
            check(c[field].strip(), "请填写" + field)
    check(c["目标读者"].strip() and c["文案语气"].strip(), "缺少受众或语气")
    check(c["运行模式"] in ("仅生成", "人工审核", "自动发表"), "模式错误")
    check(c["素材来源"] in ("用户提供", "原创", "联网搜索"), "素材来源错误")
    if c["启用水印"] or c["运行模式"] != "仅生成":
        check(c["公众号名称"].strip(), "必须填写公众号名")
    times = c["发布时间"]
    check(times and all(isinstance(t, str) and re.fullmatch(
        r"([01][0-9]|2[0-3]):[0-5][0-9]", t) for t in times)
        and times == sorted(set(times)), "时刻须为升序不重复的 HH:MM")
    low, high = c["正文字数"]
    check(type(low) is type(high) is int and 0 < low <= high, "字数范围无效")
    check(c["每条图片数"] > 0 and c["去重天数"] >= 1, "张数或去重天数无效")
    return (timezone(timedelta(hours=8)) if c["时区"] == "Asia/Shanghai"
            else ZoneInfo(c["时区"]))


def run(a):
    check(not HOME.is_relative_to(ROOT), "私有数据目录必须在 Skill 以外")
    print(CFG)
    if a.op == "初始化":
        HOME.mkdir(parents=True, exist_ok=True)
        with CFG.open("xb") as out:
            cfg = json.loads(EXAMPLE.read_text(encoding="utf8"))
            cfg["公众号名称"] = a.账号.strip()
            if not cfg["公众号名称"]:
                cfg["运行模式"] = "仅生成"
                print("尚未绑定账号，临时使用仅生成。正式配置请填写公众号名称并选择自动发表。")
            out.write(json.dumps(cfg, ensure_ascii=False, indent=2).encode("utf8"))
    c = json.loads(CFG.read_text(encoding="utf-8-sig"))
    today = datetime.now(validate(c)).date()
    print(today, c["运行模式"], c["内容赛道"], c["图片风格"], c["发布时间"])
    if a.op in ("自检", "初始化"):
        print("本地配置通过。联网、生图、浏览器、调度及公众号权限未检测。")
        return
    db = sqlite3.connect(HOME / "ledger.sqlite3", timeout=10)
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS posts(
            day TEXT, slot INTEGER, event TEXT, status TEXT, note TEXT,
            updated TEXT, PRIMARY KEY(day,slot))""")
        db.execute("CREATE TABLE IF NOT EXISTS owner(name TEXT)")
        owner = db.execute("SELECT name FROM owner").fetchone()
        if owner:
            check(owner[0] == c["公众号名称"], "账号变更，请使用独立私有目录")
        elif a.op == "占位":
            db.execute("INSERT INTO owner VALUES (?)", (c["公众号名称"],))
        start = (today - timedelta(days=c["去重天数"]-1)).isoformat()
        if a.op == "列表":
            for row in db.execute("SELECT * FROM posts WHERE day>=? ORDER BY day,slot", (start,)):
                print(*row, sep=" | ")
            return
        day = today.isoformat()
        check(1 <= a.编号 <= len(c["发布时间"]), "无此时段")
        dest = HOME / day / f"{a.编号:02d}"
        now = datetime.now(timezone.utc).isoformat()
        if a.op == "占位":
            event = re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", a.事件).casefold())
            check(event, "空选题")
            check(not db.execute("SELECT 1 FROM posts WHERE day>=? AND event=?",
                                 (start, event)).fetchone(), "近期重复选题")
            dest.mkdir(parents=True, exist_ok=True)
            db.execute("INSERT INTO posts VALUES (?,?,?,?,?,?)",
                       (day, a.编号, event, "备稿中", "", now))
        else:
            row = db.execute("SELECT status FROM posts WHERE day=? AND slot=?",
                             (day, a.编号)).fetchone()
            check(row and a.状态 in FLOW[row[0]].split(), "状态不允许，请先核对记录")
            if a.状态 in ("上传中", "提交中"):
                check(c["运行模式"] != "仅生成" and a.已授权, "缺少上传授权")
                check(a.账号 == c["公众号名称"], "账号不匹配")
                if a.状态 == "提交中":
                    check(c["运行模式"] == "自动发表", "禁止发表")
            if row[0] == "失败":
                check(a.已授权, "重试需确认")
            check(a.说明.strip(), "请记录标题或核对依据")
            db.execute("UPDATE posts SET status=?,note=?,updated=? WHERE day=? AND slot=?",
                       (a.状态, a.说明, now, day, a.编号))
    print(dest)


if __name__ == "__main__":
    if len(sys.argv) == 1 or sys.argv[1] in ('-h', '--help', '帮助'):
        print('微信公众号贴图助手\n初始化 --账号 名称    创建自动发表配置，省略账号仅试稿\n自检      检查配置\n列表      查看近期台账\n占位      编号 事件\n更新      编号 状态 说明 [--已授权 --账号 名称]')
        raise SystemExit
    p = argparse.ArgumentParser()
    subs = p.add_subparsers(dest="op", required=True)
    subs.add_parser("初始化").add_argument("--账号", default="")
    for op in ("自检", "列表"):
        subs.add_parser(op)
    reserve = subs.add_parser("占位")
    reserve.add_argument("编号", type=int)
    reserve.add_argument("事件")
    move = subs.add_parser("更新")
    move.add_argument("编号", type=int)
    move.add_argument("状态", choices=FLOW)
    move.add_argument("说明")
    move.add_argument("--已授权", action="store_true")
    move.add_argument("--账号")
    try:
        run(p.parse_args())
    except (OSError, ValueError, sqlite3.Error, ZoneInfoNotFoundError) as e:
        p.exit(1, f"{e}\n")
