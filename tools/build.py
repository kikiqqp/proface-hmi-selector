"""
合併 XML 機種資料與 data/csv/ 底下的人工資料，輸出網頁用的 data/hmi-data.js

用法:
    python tools/build.py            建置
    python tools/build.py --check    只檢查 CSV，有錯誤時結束碼為 1

CSV 一律存成 UTF-8（Excel「CSV UTF-8」格式）。規則由上往下套用，下面的列覆蓋上面的列。
"""
import csv
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CSV_DIR = DATA / "csv"

FEATURES = {
    "remoteHmi": "Remote HMI", "gpViewer": "GP-Viewer EX", "proFaceConnect": "Pro-face Connect",
    "ftp": "FTP", "web": "Web Server", "email": "E-mail", "ipsec": "IPsec", "ezLan": "EZ LAN",
}
# 資料規則：以 XML 為主，再以原廠文件或現場確認做二次查核。
# CSV 有查核結論（支援、不支援、有條件、舊版）時以查核結論為準；
# 沒有結論（空白或待確認）時採用 XML：XML 標有為右邊的狀態，標無或沒有此欄位為不支援。
XML_FALLBACK = {
    "remoteHmi": ("remoteHmiMaxXml", "yes"),   # XML 有連線數即支援，連線數一併帶入
    "ftp": ("ftpXml", "yes"),
    "email": ("emailXml", "yes"),
    "ezLan": ("ezLanXml", "yes"),
    "web": ("webXml", "ended"),               # Web Server 只支援到 GP-Pro EX 4.09.450，XML 標有視為舊版才有
}

STATUS = {"支援": "yes", "不支援": "no", "有條件": "cond", "舊版": "ended", "待確認": "unknown",
          "✓": "yes", "✗": "no", "yes": "yes", "no": "no", "cond": "cond", "ended": "ended", "unknown": "unknown"}
MOUNT = {"方形": "rect", "圓孔": "round", "盒型": "box", "手持": "handheld", "IPC": "ipc"}
SAME_CUT = {"相同": True, "不同": False, "": None}
MODEL_STATUS = {"可新建": "full", "免費版": "free", "僅開啟": "open-only", "不支援": "absent", "待確認": "unknown", "": "full"}
# 傳輸線接頭代碼：USB A 指 USB A 對 USB A 專用傳輸線（CA3-USBCB-01），Tool 指 GP2000 等舊機的圓形 Tool 連接埠
CABLE_KINDS = {"USB A", "USB mini-B", "USB micro-B", "Tool"}
FORM = {"面板": "panel", "盒型": "box", "手持": "handheld", "IPC": "ipc", "": "panel"}

errors = []


def read_csv(name):
    path = CSV_DIR / name
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = []
        for i, r in enumerate(csv.DictReader(f), start=2):
            r = {k.strip(): (v or "").strip() for k, v in r.items() if k}
            if any(r.values()):
                r["_where"] = f"{name} 第 {i} 列"
                rows.append(r)
        return rows


def num(v, where, field):
    if v == "":
        return None
    try:
        x = float(v)
        return int(x) if x.is_integer() else x
    except ValueError:
        errors.append(f"{where}：{field} 不是數字（{v}）")
        return None


def make_matcher(r):
    kind, values = r.get("比對方式", "全部") or "全部", [x.strip() for x in r.get("比對值", "").split("|") if x.strip()]
    if kind not in ("全部", "完全相同", "開頭", "XML群組", "離線名稱", "XML ID"):
        errors.append(f"{r['_where']}：比對方式只能是 全部／完全相同／開頭／XML群組／離線名稱／XML ID（{kind}）")
    return {"series": r.get("系列", ""), "kind": kind, "values": values}


def matches(mt, m):
    if mt["series"] and mt["series"] != m["series"]:
        return False
    if mt["kind"] == "完全相同":
        return m["name"] in mt["values"]
    if mt["kind"] == "開頭":
        return any(m["name"].startswith(v) for v in mt["values"])
    if mt["kind"] == "XML群組":
        return m["group"] in mt["values"]
    if mt["kind"] == "離線名稱":
        return (m.get("offlineName") or "") in mt["values"]
    if mt["kind"] == "XML ID":
        return m.get("key", "").split("|")[0] in mt["values"]
    return True


def split_src(v):
    return [x.strip() for x in v.split("|") if x.strip()]


def load_extra_models():
    out = []
    for r in read_csv("models_extra.csv"):
        w = r["_where"]
        st = r.get("最新版狀態", r.get("5x狀態", ""))
        if st not in MODEL_STATUS:
            errors.append(f"{w}：最新版狀態只能是 可新建／免費版／僅開啟／不支援")
        out.append({
            "key": f"extra|{r.get('XML群組', '')}|{r.get('機種名稱', '')}",
            "seriesXml": "", "series": r.get("系列", ""), "group": r.get("XML群組", ""),
            "name": r.get("機種名稱", ""), "offlineName": "", "form": FORM.get(r.get("型態", ""), "panel"),
            "inch": num(r.get("尺寸吋", ""), w, "尺寸吋"), "resolution": r.get("解析度代碼", ""),
            "resolutionPx": r.get("解析度像素", ""), "color": r.get("色彩", ""), "touch": r.get("觸控", ""),
            "ethernet": num(r.get("LAN埠數", ""), w, "LAN埠數"),
            "com": [{"port": c.split(" ", 1)[0], "type": c.split(" ", 1)[-1]} for c in split_src(r.get("COM埠", ""))],
            "usbA": num(r.get("USB_A", ""), w, "USB_A"), "usbMiniB": num(r.get("USB_miniB", ""), w, "USB_miniB"),
            "usbMicroB": num(r.get("USB_microB", ""), w, "USB_microB"),
            "cardSlot": {"有": True, "無": False}.get(r.get("記憶卡槽", "")),
            "ftpXml": None, "webXml": None, "emailXml": None, "ezLanXml": None,
            "remoteHmiMaxXml": num(r.get("RemoteHMI連線數", ""), w, "RemoteHMI連線數"),
            "appMemoryMB": num(r.get("使用者資料記憶體MB", ""), w, "使用者資料記憶體MB"), "appMemoryExpandedMB": None,
            "backupMemoryKB": None, "revisions": [], "firstSeen": r.get("首次版本", "") or "人工新增",
            "inVersions": [], "versions": {}, "statusLatest": MODEL_STATUS.get(st, "full"), "manualNote": r.get("備註", ""), "software": r.get("開發軟體", ""),
            "convert": {"to": r["GP-Pro EX轉換"], "src": r.get("轉換來源", "")} if r.get("GP-Pro EX轉換") else None,
        })
    return out


def build(check_only=False):
    gen = json.loads((DATA / "models.generated.json").read_text(encoding="utf-8"))
    sources = {r["代號"]: {"title": r["名稱"], "url": r["網址"]} for r in read_csv("sources.csv")}
    series = {}
    for r in read_csv("series.csv"):
        series[r["系列代號"]] = {"order": num(r["排序"], r["_where"], "排序") or 99, "label": r["顯示名稱"],
                               "tier": r["等級"], "desc": r["說明"], "url": r["原廠網址"]}
    fdefs = {r["功能代號"]: {"label": r["顯示名稱"], "desc": r["說明"], "src": split_src(r["來源"])}
             for r in read_csv("feature_defs.csv")}

    frules = []
    for r in read_csv("features.csv"):
        f = {}
        for k, lab in FEATURES.items():
            s = r.get(lab, "")
            if not s:
                continue
            if s not in STATUS:
                errors.append(f"{r['_where']}：{lab} 狀態只能是 支援／不支援／有條件／舊版／待確認（{s}）")
                continue
            v = {"s": STATUS[s]}
            if r.get(f"{lab} 備註"):
                v["n"] = r[f"{lab} 備註"]
            if r.get(f"{lab} 連線數"):
                v["conn"] = num(r[f"{lab} 連線數"], r["_where"], f"{lab} 連線數")
            if r.get(f"{lab} 最低版本"):
                v["ver"] = r[f"{lab} 最低版本"]
            f[k] = v
        frules.append({"m": make_matcher(r), "f": f, "src": split_src(r.get("來源", "")), "where": r["_where"]})

    crules = []
    for r in read_csv("cutouts.csv"):
        w = r["_where"]
        mount = MOUNT.get(r.get("安裝方式", ""))
        if not mount:
            errors.append(f"{w}：安裝方式只能是 方形／圓孔／盒型／手持／IPC")
        c = {"mount": mount}
        for key, col in (("w", "寬W"), ("h", "高H"), ("d", "圓孔直徑")):
            v = num(r.get(col, ""), w, col)
            if v is not None:
                c[key] = v
        if r.get("面板厚"):
            c["t"] = r["面板厚"]
        if r.get("需再確認", "").upper() == "Y":
            c["verify"] = True
        if r.get("備註"):
            c["n"] = r["備註"]
        if r.get("來源"):
            c["src"] = r["來源"]
        crules.append({"m": make_matcher(r), "c": c, "where": w})

    # 特殊開關（選用檔案）：沒有指定系列的為通用開關，有指定的對應到機種
    switches, srules = [], []
    if (CSV_DIR / "special_switches.csv").exists():
        for r in read_csv("special_switches.csv"):
            sw = {"sw": r["開關"], "en": r.get("英文說明", ""), "zh": r.get("中文說明", ""),
                  "use": r.get("用途", ""), "n": r.get("補充說明", ""), "series": r.get("系列", ""),
                  "feature": r.get("相關功能", "")}
            if sw["feature"] and sw["feature"] not in FEATURES:
                errors.append(f"{r['_where']}：相關功能只能是 {'、'.join(FEATURES)}（{sw['feature']}）")
            switches.append(sw)
            if sw["series"]:
                srules.append({"m": make_matcher(r), "s": sw, "where": r["_where"]})

    # 傳輸線（選用檔案）：規則由上往下套用，下面覆蓋上面
    cbrules = []
    if (CSV_DIR / "cables.csv").exists():
        for r in read_csv("cables.csv"):
            kinds = split_src(r.get("接頭", ""))
            bad = [k for k in kinds if k not in CABLE_KINDS]
            if bad:
                errors.append(f"{r['_where']}：接頭只能是 {'、'.join(sorted(CABLE_KINDS))}（{'、'.join(bad)}）")
            cb = {"t": r.get("傳輸線", ""), "kinds": kinds, "src": r.get("來源", "")}
            if r.get("備註"):
                cb["n"] = r["備註"]
            cbrules.append({"m": make_matcher(r), "cb": cb, "where": r["_where"]})

    # 停售與停修（原廠停售與推薦替換產品頁）
    drules = []
    for r in read_csv("discon.csv"):
        for k in ("停售", "停修"):
            if r.get(k) and not re.fullmatch(r"\d{4}/\d{2}/\d{2}", r[k]):
                errors.append(f"{r['_where']}：{k} 格式須為 yyyy/MM/dd（{r[k]}）")
        dd = {"code": r["訂購型號"], "eos": r.get("停售", ""), "eor": r.get("停修", ""), "src": r.get("來源", "")}
        if r.get("維修備註"):
            dd["n"] = r["維修備註"]
        drules.append({"m": make_matcher(r), "d": dd, "where": r["_where"]})

    # BLUE／BLUE Open Studio 支援（原廠支援機種頁）：沒有符合的列表示原廠清單未列
    SW = {"BLUE": "blue", "BLUE Open Studio": "bos"}
    swrules = []
    for r in read_csv("software.csv"):
        if r.get("軟體") not in SW:
            errors.append(f"{r['_where']}：軟體只能是 {'／'.join(SW)}（{r.get('軟體')}）")
            continue
        if r.get("支援") not in STATUS:
            errors.append(f"{r['_where']}：支援只能是 {'／'.join(STATUS)}（{r.get('支援')}）")
            continue
        v = {"s": STATUS[r["支援"]], "src": r.get("來源", "")}
        if r.get("版本"):
            v["v"] = r["版本"]
        if r.get("備註"):
            v["n"] = r["備註"]
        swrules.append({"m": make_matcher(r), "k": SW[r["軟體"]], "v": v, "where": r["_where"]})

    rrules = []
    for r in read_csv("replacements.csv"):
        if r.get("開口", "") not in SAME_CUT:
            errors.append(f"{r['_where']}：開口只能是 相同／不同／空白")
        rep = {"to": r["建議替換為"], "sameCutout": SAME_CUT.get(r.get("開口", "")), "src": r.get("來源", "")}
        if r.get("備註"):
            rep["n"] = r["備註"]
        rrules.append({"m": make_matcher(r), "r": rep, "where": r["_where"]})

    # 原廠規格頁的記憶體（選用檔案）：網頁以 XML 為主，這裡的數值只做註明與比對
    mrules = []
    if (CSV_DIR / "memory.csv").exists():
        for r in read_csv("memory.csv"):
            w = r["_where"]
            if not r.get("原廠型號"):
                errors.append(f"{w}：原廠型號不可空白")
            mw = {"code": r.get("原廠型號", "")}
            for key, col in (("u", "使用者資料記憶體MB"), ("b", "備份記憶體KB"), ("v", "變數區KB")):
                v = num(r.get(col, ""), w, col)
                if v is not None:
                    mw[key] = v
            if r.get("其他記憶體"):
                mw["o"] = r["其他記憶體"]
            if r.get("備註"):
                mw["n"] = r["備註"]
            mrules.append({"m": make_matcher(r), "mw": mw, "where": w})

    # 時鐘（RTC）（選用檔案）：有、無、有條件（需選購電池）、待確認
    rtcrules = []
    if (CSV_DIR / "rtc.csv").exists():
        for r in read_csv("rtc.csv"):
            st = {"有": "yes", "無": "no", "有條件": "cond", "待確認": "unknown"}.get(r.get("RTC", ""))
            if not st:
                errors.append(f"{r['_where']}：RTC 只能是 有／無／有條件／待確認")
                continue
            rv = {"s": st, "src": r.get("來源", "")}
            if r.get("備份方式"):
                rv["how"] = r["備份方式"]
            if r.get("備註"):
                rv["n"] = r["備註"]
            rtcrules.append({"m": make_matcher(r), "rt": rv, "where": r["_where"]})

    # 原廠訂購型號（選用檔案）：一個 GP-Pro EX 機種可對應多個訂購型號，依檔案順序排列，第一個為主要型號
    ocrules = []
    if (CSV_DIR / "ordercodes.csv").exists():
        for r in read_csv("ordercodes.csv"):
            w = r["_where"]
            if not r.get("訂購型號"):
                errors.append(f"{w}：訂購型號不可空白")
            if not r.get("來源"):
                errors.append(f"{w}：來源不可空白")
            if r.get("銷售狀態", "") not in ("", "現行", "已公告停售", "已停售", "即將上市"):
                errors.append(f"{w}：銷售狀態只能是 現行／已公告停售／已停售／即將上市 或空白")
            if r.get("銷售狀態") == "已公告停售" and not r.get("停售日期"):
                errors.append(f"{w}：已公告停售須填停售日期（含地區）")
            oc = {"c": r.get("訂購型號", ""), "src": r.get("來源", "")}
            for key, col in (("k", "用途"), ("st", "銷售狀態"), ("d", "停售日期"), ("n", "說明")):
                if r.get(col):
                    oc[key] = r[col]
            ocrules.append({"m": make_matcher(r), "oc": oc, "where": w})

    # OP 安裝程式（選用檔案）：GP-Pro EX 安裝目錄 OP 資料夾內的檔案用途，與各機種的關係
    oppk = []
    if (CSV_DIR / "op_packages.csv").exists():
        for r in read_csv("op_packages.csv"):
            w = r["_where"]
            if not r.get("安裝程式") or not r.get("判定") or not r.get("來源"):
                errors.append(f"{w}：安裝程式、判定、來源不可空白")
            for s_ in split_src(r.get("來源", "")):
                if s_ not in sources:
                    errors.append(f"{w}：來源代號 {s_} 不在 sources.csv")
            oppk.append({"p": r.get("安裝程式", ""), "v409": r.get("4.09.600") == "有", "v502": r.get("5.02") == "有", "t": r.get("類型", ""),
                         "how": r.get("安裝方式", ""), "c": r.get("內容", ""), "u": r.get("用途", ""), "j": r.get("判定", ""), "src": r.get("來源", "")})
    opnames = {x["p"] for x in oppk}
    oprules = []
    if (CSV_DIR / "op_models.csv").exists():
        for r in read_csv("op_models.csv"):
            w = r["_where"]
            if r.get("安裝程式") not in opnames:
                errors.append(f"{w}：安裝程式 {r.get('安裝程式')} 不在 op_packages.csv")
            if r.get("作用") not in ("新增機種", "開啟功能", "機種改名", "重新登錄"):
                errors.append(f"{w}：作用只能是 新增機種／開啟功能／機種改名／重新登錄")
            vv = split_src(r.get("OP版本", ""))
            if not vv or any(v not in ("4.09.600", "5.02") for v in vv):
                errors.append(f"{w}：OP版本只能是 4.09.600、5.02（以 | 分隔）")
            o = {"p": r.get("安裝程式", ""), "a": r.get("作用", ""), "v": vv, "src": r.get("來源", "")}
            if r.get("說明"):
                o["n"] = r["說明"]
            oprules.append({"m": make_matcher(r), "op": o, "where": w})

    # 檢查來源代號與系列代號
    for group, items in (("功能", frules), ("開口", crules), ("替換", rrules), ("特殊開關", srules), ("傳輸線", cbrules), ("停售", drules), ("軟體", swrules), ("記憶體", mrules), ("時鐘", rtcrules), ("訂購型號", ocrules), ("OP", oprules)):
        for it in items:
            if it["m"]["series"] and it["m"]["series"] not in series:
                errors.append(f"{it['where']}：系列代號 {it['m']['series']} 不在 series.csv")
            srcs = it.get("src") or [x for x in [it.get("c", {}).get("src"), it.get("r", {}).get("src")] if x]
            srcs = [y for x in srcs for y in split_src(x)] + split_src(it.get("cb", {}).get("src", ""))
            srcs += split_src(it.get("d", {}).get("src", "")) + split_src(it.get("v", {}).get("src", "")) + split_src(it.get("rt", {}).get("src", "")) + split_src(it.get("oc", {}).get("src", "")) + split_src(it.get("op", {}).get("src", ""))
            for s in srcs:
                if s not in sources:
                    errors.append(f"{it['where']}：來源代號 {s} 不在 sources.csv")

    extra = load_extra_models()
    for m in extra:
        # 首次版本（例如 4.09）以後的各版都標為最新版狀態；沒填或填 XML 以外的版本時只標最新版
        vk = lambda v: tuple(int(x) for x in v.split(".") if x.isdigit())
        first = m["firstSeen"] if m["firstSeen"] in gen["versions"] else gen["sourceVersion"]
        m["versions"] = {v: (m["statusLatest"] if vk(v) >= vk(first) else "absent") for v in gen["versions"]}
        # 不支援：GP-Pro EX 任何版本都不能開發（例如 GP2000 系列）
        if m["convert"] and m["convert"]["src"] not in sources:
            errors.append(f"機種 {m['name']}：轉換來源代號 {m['convert']['src']} 不在 sources.csv")
    extra_names = {(m["series"], m["name"]) for m in extra}
    base = [m for m in gen["models"] if (m["series"], m["name"]) not in extra_names]

    models = []
    used = set()
    for m in base + extra:
        if m["series"] not in series:
            errors.append(f"機種 {m['name']}：系列代號 {m['series']} 不在 series.csv")
        feats, fsrc, cut, reps = {}, [], None, []
        for i, it in enumerate(frules):
            if matches(it["m"], m):
                used.add(("f", i))
                feats.update(it["f"])
                fsrc += [s for s in it["src"] if s not in fsrc]
        for i, it in enumerate(crules):
            if matches(it["m"], m):
                used.add(("c", i))
                cut = it["c"]
        for i, it in enumerate(rrules):
            if matches(it["m"], m):
                used.add(("r", i))
                reps.append(it["r"])
        # 沒有查核結論（未設定或待確認）時採用 XML
        for k, (field, when_yes) in XML_FALLBACK.items():
            if feats.get(k, {}).get("s", "unknown") != "unknown":
                continue
            v = m.get(field)
            feats[k] = {"s": when_yes if v else "no"}
            if k == "remoteHmi" and v:
                feats[k]["conn"] = v
            if "S_XML" in sources and "S_XML" not in fsrc:
                fsrc.append("S_XML")
        cable = None
        for i, it in enumerate(cbrules):
            if matches(it["m"], m):
                used.add(("cb", i))
                cable = it["cb"]
        sws = []
        for i, it in enumerate(srules):
            if matches(it["m"], m):
                used.add(("s", i))
                sws.append(it["s"])
        disc = []
        for i, it in enumerate(drules):
            if matches(it["m"], m):
                used.add(("d", i))
                disc.append(it["d"])
        soft = {"blue": {"s": "no", "n": "原廠支援清單未列", "src": "S_BLUE_MODEL"}, "bos": {"s": "no", "n": "原廠支援清單未列", "src": "S_BOS_MODEL"}}
        for i, it in enumerate(swrules):
            if matches(it["m"], m):
                used.add(("sw", i))
                soft[it["k"]] = it["v"]
        memw = None
        for i, it in enumerate(mrules):
            if matches(it["m"], m):
                used.add(("mw", i))
                memw = it["mw"]
        rtc = None
        for i, it in enumerate(rtcrules):
            if matches(it["m"], m):
                used.add(("rt", i))
                rtc = it["rt"]
        ocs = []
        for i, it in enumerate(ocrules):
            if matches(it["m"], m):
                used.add(("oc", i))
                if it["oc"]["c"] not in [x["c"] for x in ocs]:
                    ocs.append(it["oc"])
        ops = []
        for i, it in enumerate(oprules):
            if matches(it["m"], m):
                used.add(("op", i))
                ops.append(it["op"])
        mm = dict(m, op=ops, oc=ocs, rtc=rtc, memWeb=memw, features=feats, featureSrc=fsrc, cutout=cut, replace=reps, switches=sws, cable=cable, discon=disc, soft=soft)
        models.append(mm)

    for tag, items in (("f", frules), ("c", crules), ("r", rrules), ("s", srules), ("cb", cbrules), ("d", drules), ("sw", swrules), ("mw", mrules), ("rt", rtcrules), ("oc", ocrules), ("op", oprules)):
        for i, it in enumerate(items):
            if (tag, i) not in used:
                print(f"提醒：{it['where']} 沒有對應到任何機種")

    if errors:
        print("發現錯誤：")
        for e in errors:
            print("  " + e)
        return False
    if check_only:
        print("檢查通過")
        return True

    models.sort(key=lambda x: (series.get(x["series"], {}).get("order", 99), x["group"], x["inch"] or 0, x["name"]))
    out = {
        "sourceVersion": gen["sourceVersion"],
        "series": series,
        "versions": gen["versions"],
        "status": {"full": "可新建專案", "free": "可新建專案（免費版可用）", "open-only": "僅可開啟舊專案，不可新建",
                   "absent": "該版本未收錄", "unknown": "該版 XML 名稱寫成代稱，狀態待確認"},
        "featureDefs": fdefs,
        "sources": sources,
        "switches": switches,
        "opPackages": oppk,
        "models": models,
    }
    # 資料庫日期：台灣時間，只有資料內容真的改變時才更新，避免每次建置都產生新提交
    target = DATA / "hmi-data.js"
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
    if target.exists():
        try:
            t = target.read_text(encoding="utf-8")
            old = json.loads(t[t.index("{"):t.rindex("}") + 1])
            if {k: v for k, v in old.items() if k != "updated"} == out and old.get("updated"):
                stamp = old["updated"]
        except ValueError:
            pass
    out = {"updated": stamp, **out}
    target.write_text("window.HMI_DATA = " + json.dumps(out, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")
    print(f"{len(models)} 筆機種 → data/hmi-data.js（資料庫日期 {stamp}）")
    return True


if __name__ == "__main__":
    ok = build(check_only="--check" in sys.argv)
    sys.exit(0 if ok else 1)
