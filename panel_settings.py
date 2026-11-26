"""管理界面设置字段与本机 TOML 的一次性保存。"""

import hashlib
import os
from pathlib import Path
import tempfile

import tomlkit


SECTIONS = {
    "autonomy": ("自主安排", "时段、地点和身体状态先筛选，通过条件才抽样。"),
    "simulation": ("反馈与模拟怀孕", "数值是角色参数。改变反馈参数不会重算已经记录的事件。"),
    "privacy": ("私聊与提示词", "白名单约束聊天操作和提示词注入。控制台由 MaiBot 登录权限保护。"),
}


def revision(raw):
    return hashlib.sha256(raw).hexdigest()


def describe(config, raw):
    groups = []
    for section, (label, help_text) in SECTIONS.items():
        model = getattr(config, section)
        schema = type(model).model_json_schema()["properties"]
        fields = []
        for key, field in schema.items():
            fields.append({"key": key, "label": field.get("label") or field.get("title") or key,
                           "description": field.get("description", ""), "type": field["type"],
                           "choices": field.get("choices_zh"),
                           "group": field.get("group", "补充设定"), "min": field.get("minimum", field.get("exclusiveMinimum")),
                           "max": field.get("maximum"), "max_length": field.get("maxLength"),
                           "multiline": key.endswith("prompt") or key == "character_anatomy"})
        groups.append({"key": section, "label": label, "description": help_text, "fields": fields})
    return {"revision": revision(raw), "groups": groups, "values": config.model_dump(include=set(SECTIONS))}


def save(path: Path, config_model, expected, changes):
    raw = path.read_bytes()
    if expected != revision(raw):
        raise ValueError("设置在别处已修改。重新载入后再保存。")
    document = tomlkit.parse(raw.decode())
    edited = document.unwrap()
    for section, fields in changes.items():
        if section not in SECTIONS or not isinstance(fields, dict):
            raise ValueError("有无法识别的设置分组。")
        allowed = config_model.model_fields[section].annotation.model_fields.keys()
        if fields.keys() - allowed:
            raise ValueError("有无法识别的设置项。")
        edited.setdefault(section, {}).update(fields)
    valid = config_model.model_validate(edited)
    normalized = valid.model_dump()
    for section, fields in changes.items():
        table = document.setdefault(section, tomlkit.table())
        for key in fields:
            table[key] = normalized[section][key]
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".settings-", delete=False) as staged:
        staged_path = Path(staged.name)
        staged.write(tomlkit.dumps(document).encode())
    try:
        if path.read_bytes() != raw:
            raise ValueError("设置在别处已修改。重新载入后再保存。")
        os.replace(staged_path, path)
    finally:
        staged_path.unlink(missing_ok=True)
    return valid
