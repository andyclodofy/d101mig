# -*- coding: utf-8 -*-
"""
Migra bancos (res.bank) de Odoo v13 a v18 y actualiza las cuentas bancarias
(res.partner.bank) ya migradas para asociarles el banco correcto.

Requiere que las cuentas bancarias (res.partner.bank) ya estén migradas.
Idempotente: puede re-ejecutarse sin duplicar registros.

Autor: andyengit
Mantenedor: andyengit
"""

from connections import odoo_v13, odoo_v18

BATCH_SIZE = 200


def migrate_banks():
    """
    Migra res.bank de v13 a v18 y asocia bancos a cuentas bancarias migradas.

    1. Identifica qué bancos de v13 están referenciados por cuentas bancarias migradas
    2. Verifica cuáles ya están migrados
    3. Crea o vincula los bancos faltantes en v18
    4. Actualiza las cuentas bancarias migradas con el bank_id correcto en v18
    """
    print("=" * 70)
    print("MIGRACIÓN DE BANCOS (res.bank)")
    print("=" * 70)

    # 1. Obtener cuentas bancarias migradas (para saber qué bancos necesitamos)
    print("\n[1/6] Obteniendo cuentas bancarias migradas...")
    migrated_banks_tracking = odoo_v18.search_read(
        "migration.tracking",
        [("model_name", "=", "res.partner.bank")],
        fields=["v13_id", "v18_id"],
    )
    bank_account_v13_to_v18 = {
        m["v13_id"]: m["v18_id"] for m in migrated_banks_tracking
    }
    print(f"  Cuentas bancarias migradas: {len(bank_account_v13_to_v18)}")

    if not bank_account_v13_to_v18:
        print("\n⚠ No hay cuentas bancarias migradas.")
        print("  Ejecuta primero: python migrate_bank_accounts.py")
        return

    # 2. Leer cuentas bancarias de v13 para obtener los bank_id referenciados
    print("\n[2/6] Leyendo cuentas bancarias de v13 para identificar bancos...")
    v13_bank_account_ids = list(bank_account_v13_to_v18.keys())
    bank_ids_needed = set()
    bank_account_to_bank = {}

    for offset in range(0, len(v13_bank_account_ids), BATCH_SIZE):
        batch_ids = v13_bank_account_ids[offset : offset + BATCH_SIZE]
        accounts = odoo_v13.search_read(
            "res.partner.bank",
            [("id", "in", batch_ids)],
            fields=["id", "bank_id"],
        )
        for acc in accounts:
            if acc.get("bank_id"):
                v13_bank_id = acc["bank_id"][0]
                bank_ids_needed.add(v13_bank_id)
                bank_account_to_bank[acc["id"]] = v13_bank_id

    print(f"  Bancos referenciados en v13: {len(bank_ids_needed)}")
    print(
        f"  Cuentas bancarias con banco asignado: {len(bank_account_to_bank)}"
    )

    if not bank_ids_needed:
        print("\n✅ Ninguna cuenta bancaria tiene un banco asociado. Nada que migrar.")
        return

    # 3. Verificar bancos ya migrados
    print("\n[3/6] Verificando bancos ya migrados...")
    already_migrated = odoo_v18.search_read(
        "migration.tracking",
        [("model_name", "=", "res.bank")],
        fields=["v13_id", "v18_id"],
    )
    bank_v13_to_v18 = {m["v13_id"]: m["v18_id"] for m in already_migrated}
    print(f"  Ya migrados: {len(bank_v13_to_v18)}")

    # Determinar cuáles faltan
    pending_bank_ids = bank_ids_needed - set(bank_v13_to_v18.keys())
    print(f"  Por migrar: {len(pending_bank_ids)}")

    # 4. Leer datos de los bancos pendientes de v13
    print("\n[4/6] Leyendo datos de bancos de v13...")
    pending_bank_ids_list = list(pending_bank_ids)
    v13_banks = []

    for offset in range(0, len(pending_bank_ids_list), BATCH_SIZE):
        batch_ids = pending_bank_ids_list[offset : offset + BATCH_SIZE]
        banks = odoo_v13.search_read(
            "res.bank",
            [("id", "in", batch_ids)],
            fields=[
                "id",
                "name",
                "bic",
                "street",
                "street2",
                "city",
                "state",
                "zip",
                "country",
                "phone",
                "email",
                "active",
            ],
        )
        v13_banks.extend(banks)

    print(f"  Bancos leídos de v13: {len(v13_banks)}")

    # 5. Migrar bancos
    print("\n[5/6] Migrando bancos...")
    migrated = 0
    linked = 0
    errors = []

    for bank in v13_banks:
        try:
            v13_id = bank["id"]

            # Buscar en v18 por BIC primero (más preciso)
            existing = None
            if bank.get("bic"):
                existing_records = odoo_v18.search_read(
                    "res.bank",
                    [("bic", "=", bank["bic"])],
                    fields=["id"],
                    limit=1,
                )
                if existing_records:
                    existing = existing_records[0]

            # Si no se encontró por BIC, buscar por nombre
            if not existing and bank.get("name"):
                existing_records = odoo_v18.search_read(
                    "res.bank",
                    [("name", "=", bank["name"])],
                    fields=["id"],
                    limit=1,
                )
                if existing_records:
                    existing = existing_records[0]

            if existing:
                new_id = existing["id"]
                print(
                    f"  ≡ Ya existe banco '{bank['name']}' -> v18 ID: {new_id} (vinculando)"
                )
                linked += 1
            else:
                vals = {
                    "name": bank["name"],
                    "active": bank.get("active", True),
                }

                if bank.get("bic"):
                    vals["bic"] = bank["bic"]
                if bank.get("street"):
                    vals["street"] = bank["street"]
                if bank.get("street2"):
                    vals["street2"] = bank["street2"]
                if bank.get("city"):
                    vals["city"] = bank["city"]
                if bank.get("zip"):
                    vals["zip"] = bank["zip"]
                if bank.get("phone"):
                    vals["phone"] = bank["phone"]
                if bank.get("email"):
                    vals["email"] = bank["email"]

                # Resolver country
                if bank.get("country"):
                    v13_country_id = bank["country"][0]
                    v13_country = odoo_v13.search_read(
                        "res.country",
                        [("id", "=", v13_country_id)],
                        fields=["code"],
                        limit=1,
                    )
                    if v13_country:
                        v18_country = odoo_v18.search_read(
                            "res.country",
                            [("code", "=", v13_country[0]["code"])],
                            fields=["id"],
                            limit=1,
                        )
                        if v18_country:
                            vals["country"] = v18_country[0]["id"]

                # Resolver state
                if bank.get("state"):
                    v13_state_id = bank["state"][0]
                    v13_state = odoo_v13.search_read(
                        "res.country.state",
                        [("id", "=", v13_state_id)],
                        fields=["code", "country_id"],
                        limit=1,
                    )
                    if v13_state and v13_state[0].get("country_id"):
                        v13_country_of_state = odoo_v13.search_read(
                            "res.country",
                            [("id", "=", v13_state[0]["country_id"][0])],
                            fields=["code"],
                            limit=1,
                        )
                        if v13_country_of_state:
                            v18_state = odoo_v18.search_read(
                                "res.country.state",
                                [
                                    ("code", "=", v13_state[0]["code"]),
                                    (
                                        "country_id.code",
                                        "=",
                                        v13_country_of_state[0]["code"],
                                    ),
                                ],
                                fields=["id"],
                                limit=1,
                            )
                            if v18_state:
                                vals["state"] = v18_state[0]["id"]

                new_id = odoo_v18.create("res.bank", vals)
                print(
                    f"  ✓ '{bank['name']}' (v13:{v13_id} -> v18:{new_id})"
                )
                migrated += 1

            # Registrar en migration.tracking
            bank_v13_to_v18[v13_id] = new_id
            odoo_v18.create(
                "migration.tracking",
                {
                    "name": f"res.bank:{v13_id}",
                    "model_name": "res.bank",
                    "v13_id": v13_id,
                    "v18_id": new_id,
                },
            )

        except Exception as e:
            error_msg = f"[{bank['id']}] {bank.get('name', '?')}: {str(e)[:100]}"
            errors.append(error_msg)
            print(f"  ✗ {bank.get('name', '?')}: {str(e)[:80]}")

    # 6. Actualizar cuentas bancarias migradas con el bank_id correcto
    print("\n[6/6] Asociando bancos a cuentas bancarias migradas...")
    updated = 0
    skipped_no_bank = 0
    update_errors = []

    for v13_acc_id, v13_bank_id in bank_account_to_bank.items():
        try:
            v18_acc_id = bank_account_v13_to_v18.get(v13_acc_id)
            if not v18_acc_id:
                continue

            v18_bank_id = bank_v13_to_v18.get(v13_bank_id)
            if not v18_bank_id:
                skipped_no_bank += 1
                continue

            # Verificar si ya tiene el banco correcto
            current = odoo_v18.search_read(
                "res.partner.bank",
                [("id", "=", v18_acc_id)],
                fields=["bank_id"],
                limit=1,
            )

            if current and current[0].get("bank_id"):
                current_bank_id = current[0]["bank_id"][0]
                if current_bank_id == v18_bank_id:
                    continue

            odoo_v18.write(
                "res.partner.bank",
                [v18_acc_id],
                {"bank_id": v18_bank_id},
            )
            updated += 1

        except Exception as e:
            error_msg = (
                f"acc v13:{v13_acc_id} -> bank v13:{v13_bank_id}: {str(e)[:100]}"
            )
            update_errors.append(error_msg)

    print(f"  Cuentas actualizadas con banco: {updated}")
    if skipped_no_bank:
        print(f"  Saltadas (banco no migrado): {skipped_no_bank}")
    if update_errors:
        print(f"  Errores al actualizar: {len(update_errors)}")

    # Resumen
    print("\n" + "=" * 70)
    print("RESUMEN")
    print("=" * 70)
    print(f"Bancos referenciados en v13: {len(bank_ids_needed)}")
    print(f"Ya migrados (previo): {len(already_migrated)}")
    print(f"Vinculados a existentes en v18: {linked}")
    print(f"Creados nuevos en v18: {migrated}")
    print(f"Errores en bancos: {len(errors)}")
    print(f"Cuentas bancarias actualizadas con banco: {updated}")
    print(f"Errores al actualizar cuentas: {len(update_errors)}")

    if errors:
        print("\nPrimeros 10 errores (bancos):")
        for err in errors[:10]:
            print(f"  - {err}")

    if update_errors:
        print("\nPrimeros 10 errores (actualización cuentas):")
        for err in update_errors[:10]:
            print(f"  - {err}")


if __name__ == "__main__":
    migrate_banks()
