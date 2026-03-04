# -*- coding: utf-8 -*-
"""
Migra mandatos bancarios (account.banking.mandate) de Odoo v13 a v18.

Requiere que las cuentas bancarias (res.partner.bank) ya estén migradas.
Solo migra mandatos de contactos ya migrados (via migration.tracking).
Idempotente: puede re-ejecutarse sin duplicar registros.

Autor: andyengit
Mantenedor: andyengit
"""

from connections import odoo_v13, odoo_v18
from migration_utils import get_v18_id

BATCH_SIZE = 200


def migrate_bank_mandates():
    """
    Migra account.banking.mandate de v13 a v18.

    1. Obtiene contactos migrados y cuentas bancarias migradas
    2. Lee mandatos de v13 para esos contactos
    3. Verifica cuáles ya están migrados
    4. Crea los faltantes en v18 y registra en migration.tracking
    """
    print("=" * 70)
    print("MIGRACIÓN DE MANDATOS BANCARIOS (account.banking.mandate)")
    print("=" * 70)

    # 1. Obtener contactos migrados
    print("\n[1/5] Obteniendo contactos migrados...")
    migrated_partners = odoo_v18.search_read(
        "migration.tracking",
        [("model_name", "=", "res.partner")],
        fields=["v13_id", "v18_id"],
    )
    partner_v13_to_v18 = {m["v13_id"]: m["v18_id"] for m in migrated_partners}
    print(f"  Contactos migrados: {len(partner_v13_to_v18)}")

    # 2. Obtener cuentas bancarias migradas
    print("\n[2/5] Obteniendo cuentas bancarias migradas...")
    migrated_banks = odoo_v18.search_read(
        "migration.tracking",
        [("model_name", "=", "res.partner.bank")],
        fields=["v13_id", "v18_id"],
    )
    bank_v13_to_v18 = {m["v13_id"]: m["v18_id"] for m in migrated_banks}
    print(f"  Cuentas bancarias migradas: {len(bank_v13_to_v18)}")

    if not bank_v13_to_v18:
        print("\n⚠ No hay cuentas bancarias migradas.")
        print("  Ejecuta primero: python migrate_bank_accounts.py")
        return

    # 3. Obtener mandatos ya migrados
    print("\n[3/5] Verificando mandatos ya migrados...")
    already_migrated = odoo_v18.search_read(
        "migration.tracking",
        [("model_name", "=", "account.banking.mandate")],
        fields=["v13_id"],
    )
    migrated_v13_ids = {m["v13_id"] for m in already_migrated}
    print(f"  Ya migrados: {len(migrated_v13_ids)}")

    # 4. Leer mandatos de v13 para contactos migrados
    print("\n[4/5] Leyendo mandatos de v13...")
    v13_partner_ids = list(partner_v13_to_v18.keys())

    all_mandates = []
    for offset in range(0, len(v13_partner_ids), BATCH_SIZE):
        batch_ids = v13_partner_ids[offset : offset + BATCH_SIZE]
        mandates = odoo_v13.search_read(
            "account.banking.mandate",
            [("partner_id", "in", batch_ids)],
            fields=[
                "id",
                "partner_bank_id",
                "partner_id",
                "company_id",
                "unique_mandate_reference",
                "type",
                "scheme",
                "recurrent_sequence_type",
                "signature_date",
                "state",
                "format",
            ],
        )
        all_mandates.extend(mandates)

    print(f"  Mandatos en v13: {len(all_mandates)}")

    # Filtrar los que ya están migrados
    to_migrate = [m for m in all_mandates if m["id"] not in migrated_v13_ids]
    print(f"  Por migrar: {len(to_migrate)}")

    if not to_migrate:
        print("\n✅ Todos los mandatos ya están migrados.")
        return

    # 5. Migrar mandatos
    print("\n[5/5] Migrando mandatos...")
    migrated = 0
    skipped_bank = 0
    skipped_partner = 0
    errors = []

    for mandate in to_migrate:
        try:
            # Resolver partner_id
            v13_partner_id = mandate["partner_id"][0]
            v18_partner_id = partner_v13_to_v18.get(v13_partner_id)

            if not v18_partner_id:
                skipped_partner += 1
                continue

            # Resolver partner_bank_id
            v13_bank_id = (
                mandate["partner_bank_id"][0]
                if mandate.get("partner_bank_id")
                else None
            )
            v18_bank_id = None

            if v13_bank_id:
                v18_bank_id = bank_v13_to_v18.get(v13_bank_id)

            if not v18_bank_id:
                skipped_bank += 1
                ref = mandate.get("unique_mandate_reference", "?")
                print(
                    f"  ⊘ Mandato {ref}: cuenta bancaria v13:{v13_bank_id} no migrada"
                )
                continue

            # Verificar si ya existe en v18 por referencia única + partner
            existing = None
            if mandate.get("unique_mandate_reference"):
                existing_records = odoo_v18.search_read(
                    "account.banking.mandate",
                    [
                        (
                            "unique_mandate_reference",
                            "=",
                            mandate["unique_mandate_reference"],
                        ),
                        ("partner_id", "=", v18_partner_id),
                    ],
                    fields=["id"],
                    limit=1,
                )
                if existing_records:
                    existing = existing_records[0]

            if existing:
                # Ya existe, solo registrar en tracking
                new_id = existing["id"]
                ref = mandate.get("unique_mandate_reference", "?")
                print(f"  ≡ Ya existe mandato {ref} -> v18 ID: {new_id} (tracking)")
            else:
                # Preparar valores — crear como draft primero
                vals = {
                    "partner_bank_id": v18_bank_id,
                    "partner_id": v18_partner_id,
                    "type": mandate.get("type") or "recurrent",
                    "scheme": mandate.get("scheme") or "CORE",
                    "recurrent_sequence_type": mandate.get("recurrent_sequence_type")
                    or "recurring",
                }

                if mandate.get("unique_mandate_reference"):
                    vals["unique_mandate_reference"] = mandate[
                        "unique_mandate_reference"
                    ]

                if mandate.get("signature_date"):
                    vals["signature_date"] = mandate["signature_date"]

                if mandate.get("format"):
                    vals["format"] = mandate["format"]

                # Crear en v18
                new_id = odoo_v18.create("account.banking.mandate", vals)

                # Si el mandato estaba en estado 'valid' en v13, validarlo en v18
                v13_state = mandate.get("state", "draft")
                if v13_state == "valid":
                    try:
                        odoo_v18.execute(
                            "account.banking.mandate", "validate", [new_id]
                        )
                    except Exception:
                        # Intentar con write directo si el método no existe
                        try:
                            odoo_v18.write(
                                "account.banking.mandate",
                                [new_id],
                                {"state": "valid"},
                            )
                        except Exception as e2:
                            print(
                                f"    ⚠ No se pudo validar mandato {new_id}: {str(e2)[:60]}"
                            )

                ref = mandate.get("unique_mandate_reference", "?")
                print(
                    f"  ✓ {ref} (v13:{mandate['id']} -> v18:{new_id}) state:{v13_state}"
                )

            # Registrar en migration.tracking
            odoo_v18.create(
                "migration.tracking",
                {
                    "name": f"account.banking.mandate:{mandate['id']}",
                    "model_name": "account.banking.mandate",
                    "v13_id": mandate["id"],
                    "v18_id": new_id,
                },
            )

            migrated += 1

        except Exception as e:
            ref = mandate.get("unique_mandate_reference", "?")
            error_msg = f"[{mandate['id']}] {ref}: {str(e)[:100]}"
            errors.append(error_msg)
            print(f"  ✗ {ref}: {str(e)[:80]}")

    # Resumen
    print("\n" + "=" * 70)
    print("RESUMEN")
    print("=" * 70)
    print(f"Total mandatos en v13 (contactos migrados): {len(all_mandates)}")
    print(f"Ya migrados (previo): {len(migrated_v13_ids)}")
    print(f"Migrados ahora: {migrated}")
    print(f"Saltados (cuenta bancaria no migrada): {skipped_bank}")
    print(f"Saltados (partner no encontrado): {skipped_partner}")
    print(f"Errores: {len(errors)}")

    if errors:
        print("\nPrimeros 10 errores:")
        for err in errors[:10]:
            print(f"  - {err}")


if __name__ == "__main__":
    migrate_bank_mandates()
