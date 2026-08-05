"""从 shipping_rates.xlsx 提取政策语料，供 PolicyService 检索与合规校验。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pandas as pd


def _cell(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value).strip()
    return text or None


def _keywords_from_text(text: str) -> list[str]:
    tokens = re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z]{3,}|\d+", text)
    seen: set[str] = set()
    result: list[str] = []
    for token in tokens:
        lower = token.lower()
        if lower not in seen:
            seen.add(lower)
            result.append(token)
    return result[:30]


def _doc(
    *,
    doc_id: str,
    category: str,
    title: str,
    content: str,
    applies_to: list[str] | None = None,
    source_sheet: str,
    source_row: int | None = None,
    extra_keywords: list[str] | None = None,
) -> dict[str, Any]:
    keywords = _keywords_from_text(f"{title} {content}")
    if extra_keywords:
        for word in extra_keywords:
            if word not in keywords:
                keywords.append(word)
    return {
        "doc_id": doc_id,
        "category": category,
        "title": title,
        "content": content.strip(),
        "applies_to": applies_to or ["*"],
        "keywords": keywords,
        "source_sheet": source_sheet,
        "source_row": source_row,
    }


def parse_channel_guide(excel_path: Path) -> list[dict[str, Any]]:
    df = pd.read_excel(excel_path, sheet_name="目录导航", header=None)
    docs: list[dict[str, Any]] = []
    for row_idx, row in df.iterrows():
        seq = _cell(row.iloc[1])
        channel = _cell(row.iloc[2])
        advantage = _cell(row.iloc[4])
        warehouse = _cell(row.iloc[6])
        if not channel or not advantage:
            continue
        if channel in {"渠道", "序列"}:
            continue
        title = f"{channel} 渠道说明"
        content_parts = [f"优势：{advantage}"]
        if warehouse:
            content_parts.append(f"交货仓库：{warehouse}")
        docs.append(
            _doc(
                doc_id=f"channel_guide_{row_idx}",
                category="channel_guide",
                title=title,
                content="；".join(content_parts),
                applies_to=[channel.replace("印度-", "印度").replace("-", "")],
                source_sheet="目录导航",
                source_row=int(row_idx),
                extra_keywords=[channel, advantage[:20] if advantage else ""],
            )
        )
    return docs


def parse_battery_packaging(excel_path: Path) -> list[dict[str, Any]]:
    df = pd.read_excel(excel_path, sheet_name="电池包装规范", header=None)
    docs: list[dict[str, Any]] = []
    for row_idx, row in df.iterrows():
        label = _cell(row.iloc[0])
        detail = _cell(row.iloc[1])
        if not label or not detail:
            continue
        if "包装规范" in label and row_idx == 0:
            continue
        docs.append(
            _doc(
                doc_id=f"packaging_{row_idx}",
                category="packaging",
                title=f"电池包装：{label}",
                content=detail,
                applies_to=["KDDP-纯电池", "KDDP-5类", "印度空派DDP", "*"],
                source_sheet="电池包装规范",
                source_row=int(row_idx),
                extra_keywords=["电池", "纯电", "包装", "报关", "危包证"],
            )
        )
    return docs


def parse_bis_certification(excel_path: Path) -> list[dict[str, Any]]:
    df = pd.read_excel(excel_path, sheet_name="22强制BIS产品清单参考", header=None)
    docs: list[dict[str, Any]] = []
    current_category = "General"
    for row_idx, row in df.iterrows():
        col0 = _cell(row.iloc[0])
        is_no = _cell(row.iloc[2])
        if not col0:
            continue
        if col0 in {"No.", "LIST OF PRODUCTS UNDER MANDATORY CERTIFICATION"}:
            continue
        if is_no and re.match(r"^IS\s", is_no):
            product = current_category if current_category != "General" else col0
            docs.append(
                _doc(
                    doc_id=f"bis_{row_idx}",
                    category="certification",
                    title=f"BIS 强制认证：{product}",
                    content=f"产品/品类：{product}；标准号：{is_no}。出口印度需确认 BIS 认证及涉证渠道。",
                    applies_to=["印度空派DDP", "印度海派DDP", "*"],
                    source_sheet="22强制BIS产品清单参考",
                    source_row=int(row_idx),
                    extra_keywords=["BIS", "认证", "涉证", product],
                )
            )
        elif not is_no and not re.match(r"^\d+$", col0):
            current_category = col0
    return docs


def parse_channel_policies(channels: dict[str, Any]) -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    for channel_name, channel_data in channels.items():
        channel_label = channel_data.get("channel", channel_name)

        for surcharge in channel_data.get("surcharges", []):
            title = surcharge.get("title", "附加费")
            detail = surcharge.get("detail", "")
            if not detail:
                continue
            docs.append(
                _doc(
                    doc_id=f"surcharge_{channel_name}_{title[:20]}",
                    category="surcharge",
                    title=f"{channel_label} {title}",
                    content=detail,
                    applies_to=[channel_label],
                    source_sheet=channel_name,
                    extra_keywords=["附加费", channel_label],
                )
            )

        for note in channel_data.get("notes", []):
            docs.append(
                _doc(
                    doc_id=f"note_{channel_name}_{hash(note) % 100000}",
                    category="cargo_note",
                    title=f"{channel_label} 备注",
                    content=note,
                    applies_to=[channel_label],
                    source_sheet=channel_name,
                )
            )

        for cargo_code, payload in channel_data.get("rates", {}).items():
            description = payload.get("description")
            notes = payload.get("notes")
            if description:
                docs.append(
                    _doc(
                        doc_id=f"cargo_desc_{cargo_code}",
                        category="cargo_note",
                        title=f"{cargo_code} 货类说明",
                        content=description,
                        applies_to=[channel_label, cargo_code],
                        source_sheet=channel_name,
                        extra_keywords=[cargo_code, description[:30]],
                    )
                )
            if notes:
                docs.append(
                    _doc(
                        doc_id=f"cargo_notes_{cargo_code}",
                        category="cargo_note",
                        title=f"{cargo_code} 注意事项",
                        content=notes,
                        applies_to=[channel_label, cargo_code],
                        source_sheet=channel_name,
                        extra_keywords=[cargo_code],
                    )
                )

        warehouse = channel_data.get("warehouse")
        if warehouse:
            docs.append(
                _doc(
                    doc_id=f"warehouse_{channel_name}",
                    category="delivery",
                    title=f"{channel_label} 仓库说明",
                    content=f"默认交货/自提仓库：{warehouse}。价格组成：{' + '.join(channel_data.get('price_composition', []))}",
                    applies_to=[channel_label],
                    source_sheet=channel_name,
                    extra_keywords=["仓库", warehouse],
                )
            )

        for zone in channel_data.get("delivery_zones", []):
            zone_name = zone.get("zone", "")
            patterns = zone.get("postal_patterns", [])
            fee = zone.get("fee_per_kg")
            eta = zone.get("eta")
            pattern_text = "；".join(
                f"{p.get('postal_pattern', '')} {p.get('city', '')}".strip()
                for p in patterns[:5]
            )
            docs.append(
                _doc(
                    doc_id=f"delivery_zone_{channel_name}_{zone_name}",
                    category="delivery",
                    title=f"{channel_label} {zone_name} 派送分区",
                    content=f"邮编分区：{pattern_text}；派送单价：{fee} RMB/KG；时效：{eta or '见渠道'}",
                    applies_to=[channel_label, zone_name],
                    source_sheet=channel_name,
                    extra_keywords=["派送", zone_name, "邮编"],
                )
            )

    return docs


def parse_meta_rule_policies(meta_rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    for rule in meta_rules:
        docs.append(
            _doc(
                doc_id=f"billing_{rule['rule_id']}",
                category="billing_rule",
                title=rule["rule_id"],
                content=rule["description"],
                applies_to=rule.get("applies_to", ["*"]),
                source_sheet="meta_rules",
                extra_keywords=[rule["rule_id"], rule["description"][:20]],
            )
        )
    return docs


def parse_oda_policy(oda_prefix_map: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    if not oda_prefix_map:
        return []
    high_extra = [
        prefix
        for prefix, info in oda_prefix_map.items()
        if float(info.get("oda_extra") or 0) > 0
    ]
    sample = high_extra[:20]
    return [
        _doc(
            doc_id="oda_remote_policy",
            category="delivery",
            title="ODA 偏远邮编分区",
            content=(
                f"印度 ODA 偏远分区共 {len(high_extra)} 个邮编前缀需额外派送费。"
                f"示例前缀：{', '.join(sample)}。"
                "具体以 ODA 邮编表及 K5 偏远 API 判定为准。"
            ),
            applies_to=["印度海派DDP", "印度空派DDP"],
            source_sheet="ODA邮编",
            extra_keywords=["ODA", "偏远", "邮编"],
        )
    ]


def build_policy_corpus(
    excel_path: Path,
    *,
    channels: dict[str, Any],
    meta_rules: list[dict[str, Any]],
    oda_prefix_map: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """聚合 Excel 全部政策因素为可检索文档列表。"""
    xl = pd.ExcelFile(excel_path)
    docs: list[dict[str, Any]] = []

    if "目录导航" in xl.sheet_names:
        docs.extend(parse_channel_guide(excel_path))
    if "电池包装规范" in xl.sheet_names:
        docs.extend(parse_battery_packaging(excel_path))
    if "22强制BIS产品清单参考" in xl.sheet_names:
        docs.extend(parse_bis_certification(excel_path))

    docs.extend(parse_channel_policies(channels))
    docs.extend(parse_meta_rule_policies(meta_rules))
    docs.extend(parse_oda_policy(oda_prefix_map))

    seen_ids: set[str] = set()
    unique: list[dict[str, Any]] = []
    for doc in docs:
        if doc["doc_id"] in seen_ids:
            continue
        seen_ids.add(doc["doc_id"])
        if doc["content"]:
            unique.append(doc)
    return unique
