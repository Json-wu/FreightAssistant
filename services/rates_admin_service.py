from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import UploadFile

from schemas.rates_admin import (
    AirRateRow,
    DeliveryRateRow,
    MetaRuleRow,
    RatesOperationResponse,
    RatesTablesResponse,
    RatesTablesUpdateRequest,
    SeaRateRow,
)
from scripts.convert_excel import convert_excel
from utils.delivery_rates import get_delivery_rates, normalize_transport

ROOT = Path(__file__).resolve().parent.parent
RATES_CONFIG_PATH = ROOT / "data" / "rates_config.json"
EXCEL_PATH = ROOT / "data" / "shipping_rates.xlsx"
PRIMARY_COUNTRY = "印度"


class RatesAdminService:
    def __init__(self, config_path: Path | None = None, excel_path: Path | None = None) -> None:
        self._config_path = config_path or RATES_CONFIG_PATH
        self._excel_path = excel_path or EXCEL_PATH

    def load_config(self) -> dict[str, Any]:
        with self._config_path.open(encoding="utf-8") as file:
            return json.load(file)

    def save_config(self, config: dict[str, Any]) -> RatesOperationResponse:
        meta = config.setdefault("meta", {})
        meta["updated_at"] = datetime.now(UTC).isoformat()
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        with self._config_path.open("w", encoding="utf-8") as file:
            json.dump(config, file, ensure_ascii=False, indent=2)
        return RatesOperationResponse(
            success=True,
            message="rates_config.json 已保存",
            meta=meta,
        )

    @staticmethod
    def config_to_tables(config: dict[str, Any]) -> RatesTablesResponse:
        meta_rules = [
            MetaRuleRow(
                rule_id=str(rule.get("rule_id", "")),
                description=str(rule.get("description", "")),
                applies_to=", ".join(rule.get("applies_to", [])),
                logic_json=json.dumps(rule.get("logic", {}), ensure_ascii=False, indent=2),
            )
            for rule in config.get("meta_rules", [])
        ]

        sea_rates: list[SeaRateRow] = []
        air_rates: list[AirRateRow] = []
        india_rates = config.get("rates", {}).get(PRIMARY_COUNTRY, {})

        for cargo_code, payload in sorted(india_rates.items()):
            if not isinstance(payload, dict):
                continue
            meta = payload.get("_meta", {})
            description = str(meta.get("description") or payload.get("description") or "")
            flat = payload.get("_flat")
            if isinstance(flat, dict):
                sea_rates.append(
                    SeaRateRow(
                        cargo_code=cargo_code,
                        description=description,
                        price=float(flat.get("price") or 0),
                        unit=str(flat.get("unit") or "RMB/CBM"),
                        channel=str(flat.get("channel") or meta.get("channel") or "印度海派DDP"),
                        notes=str(meta.get("notes") or payload.get("notes") or "") or None,
                    )
                )
                continue

            for tier, tier_data in payload.items():
                if tier.startswith("_") or not isinstance(tier_data, dict):
                    continue
                air_rates.append(
                    AirRateRow(
                        cargo_code=cargo_code,
                        tier=tier,
                        price=tier_data.get("price"),
                        unit=str(tier_data.get("unit") or "RMB/KG"),
                        description=description,
                    )
                )

        delivery_rates = [
            DeliveryRateRow(
                zone=str(row.get("zone", "")),
                transport=normalize_transport(str(row.get("transport") or "sea")),
                postal_prefixes=str(row.get("postal_prefixes") or ""),
                fee_per_kg=float(row.get("fee_per_kg") or 0),
                min_fee=float(row["min_fee"]) if row.get("min_fee") is not None else None,
                rule_type=str(row.get("rule_type") or "standard"),
                surcharge_per_kg=float(row["surcharge_per_kg"]) if row.get("surcharge_per_kg") is not None else None,
                min_surcharge=float(row["min_surcharge"]) if row.get("min_surcharge") is not None else None,
                notes=str(row.get("notes") or ""),
            )
            for row in get_delivery_rates(config)
        ]

        return RatesTablesResponse(
            meta=config.get("meta", {}),
            meta_rules=meta_rules,
            sea_rates=sea_rates,
            air_rates=air_rates,
            delivery_rates=delivery_rates,
        )

    def apply_tables_to_config(
        self,
        config: dict[str, Any],
        tables: RatesTablesUpdateRequest,
    ) -> dict[str, Any]:
        config["meta_rules"] = [
            {
                "rule_id": row.rule_id,
                "description": row.description,
                "applies_to": [part.strip() for part in row.applies_to.split(",") if part.strip()],
                "logic": json.loads(row.logic_json or "{}"),
            }
            for row in tables.meta_rules
        ]

        india_rates = config.setdefault("rates", {}).setdefault(PRIMARY_COUNTRY, {})

        for row in tables.sea_rates:
            entry = india_rates.setdefault(row.cargo_code, {})
            entry["_flat"] = {
                "price": row.price,
                "unit": row.unit,
                "channel": row.channel,
            }
            entry["_meta"] = {
                **entry.get("_meta", {}),
                "channel": row.channel,
                "transport": "sea",
                "trade_term": "DDP",
                "description": row.description,
                "notes": row.notes,
            }

        grouped_air: dict[str, list[AirRateRow]] = {}
        for row in tables.air_rates:
            grouped_air.setdefault(row.cargo_code, []).append(row)

        for cargo_code, rows in grouped_air.items():
            entry = india_rates.setdefault(cargo_code, {})
            description = next((row.description for row in rows if row.description), "")
            entry["_meta"] = {
                **entry.get("_meta", {}),
                "channel": "印度空派DDP",
                "transport": "air",
                "trade_term": "DDP",
                "description": description,
            }
            for row in rows:
                tier_payload = entry.setdefault(row.tier, {})
                if isinstance(tier_payload, dict):
                    tier_payload["price"] = row.price
                    tier_payload["unit"] = row.unit
                    tier_payload["channel"] = "印度空派DDP"

        config["delivery_fee_rates"] = [
            {
                "zone": row.zone,
                "transport": row.transport,
                "postal_prefixes": row.postal_prefixes,
                "fee_per_kg": row.fee_per_kg,
                "min_fee": row.min_fee,
                "rule_type": row.rule_type,
                **({"surcharge_per_kg": row.surcharge_per_kg} if row.surcharge_per_kg is not None else {}),
                **({"min_surcharge": row.min_surcharge} if row.min_surcharge is not None else {}),
                "notes": row.notes,
            }
            for row in tables.delivery_rates
        ]

        return config

    def get_tables(self) -> RatesTablesResponse:
        return self.config_to_tables(self.load_config())

    def save_tables(self, tables: RatesTablesUpdateRequest) -> RatesOperationResponse:
        config = self.apply_tables_to_config(self.load_config(), tables)
        return self.save_config(config)

    def export_excel_path(self) -> Path:
        if not self._excel_path.exists():
            raise FileNotFoundError(f"Excel 文件不存在: {self._excel_path}")
        return self._excel_path

    async def import_excel(self, upload: UploadFile) -> RatesOperationResponse:
        if not upload.filename or not upload.filename.lower().endswith((".xlsx", ".xls")):
            raise ValueError("请上传 .xlsx 格式的价目表文件")

        temp_path = self._excel_path.with_suffix(".upload.xlsx")
        content = await upload.read()
        temp_path.write_bytes(content)

        config = convert_excel(temp_path)
        if self._excel_path.exists():
            backup_path = self._excel_path.with_suffix(
                f".backup_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.xlsx",
            )
            shutil.copy2(self._excel_path, backup_path)

        shutil.move(str(temp_path), str(self._excel_path))
        config["meta"]["source_file"] = self._excel_path.name
        config["meta"]["imported_at"] = datetime.now(UTC).isoformat()
        result = self.save_config(config)
        result.message = "Excel 已导入并重新生成 rates_config.json"
        return result

    def convert_existing_excel(self) -> RatesOperationResponse:
        if not self._excel_path.exists():
            raise FileNotFoundError(f"Excel 文件不存在: {self._excel_path}")
        config = convert_excel(self._excel_path)
        result = self.save_config(config)
        result.message = "已根据当前 shipping_rates.xlsx 重新生成 rates_config.json"
        return result
