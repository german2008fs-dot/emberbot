"""Собирает raskroy.html (Mini App) из шаблона и raskroy_config.json: python3 build_app.py"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
cfg = json.load(open(os.path.join(HERE, "raskroy_config.json"), encoding="utf-8"))
keys = ["groups", "group_emoji", "stations", "routes", "slot_times", "questions", "schedule", "prizes", "rules", "presets"]
data = {k: cfg[k] for k in keys}
data["brands_plain"] = cfg["brands"].replace("«", "").replace("»", "")
tpl = open(os.path.join(HERE, "raskroy_app.template.html"), encoding="utf-8").read()
out = tpl.replace("__CFG__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
open(os.path.join(HERE, "raskroy.html"), "w", encoding="utf-8").write(out)
print("raskroy.html готов")
