# -*- coding: utf-8 -*-
"""
Migra cuentas bancarias (res.partner.bank) de Odoo v13 a v18.

Solo migra cuentas de contactos ya migrados (via migration.tracking).
Idempotente: puede re-ejecutarse sin duplicar registros.

Autor: andyengit
Mantenedor: andyengit
"""

from connections import odoo_v13, odoo_v18
from migration_utils import get_v18_id

BATCH_SIZE = 200


def migrate_bank_accounts():
    """
    Migra res.partner.bank de v13 a v18.

    1. Obtiene contactos migrados desde migration.tracking
    2. Lee cuentas bancarias de v13 para esos contactos
    3. Verifica cuáles ya están migradas
    4. Crea las faltantes en v18 y registra en migration.tracking
    """
    print("=" * 70)
    print("MIGRACIÓN DE CUENTAS BANCARIAS (res.partner.bank)")
    print("=" * 70)

    # 1. Obtener todos los contactos migrados
    print("\n[1/5] Obteniendo contactos migrados...")
    migrated_partners = odoo_v18.search_read(
        "migration.tracking",
        [("model_name", "=", "res.partner")],
        fields=["v13_id", "v18_id"],
    )
    partner_v13_to_v18 = {m["v13_id"]: m["v18_id"] for m in migrated_partners}
    print(f"  Contactos migrados: {len(partner_v13_to_v18)}")

    if not partner_v13_to_v18:
        print("No hay contactos migrados. Nada que hacer.")
        return

    # 2. Obtener cuentas bancarias ya migradas
    print("\n[2/5] Verificando cuentas bancarias ya migradas...")
    already_migrated = odoo_v18.search_read(
        "migration.tracking",
        [("model_name", "=", "res.partner.bank")],
        fields=["v13_id"],
    )
    migrated_v13_ids = {m["v13_id"] for m in already_migrated}
    print(f"  Ya migradas: {len(migrated_v13_ids)}")

    # 3. Obtener cuentas bancarias de v13 para contactos migrados
    print("\n[3/5] Leyendo cuentas bancarias de v13...")
    v13_partner_ids = list(partner_v13_to_v18.keys())

    all_bank_accounts = []
    for offset in range(0, len(v13_partner_ids), BATCH_SIZE):
        batch_ids = v13_partner_ids[offset : offset + BATCH_SIZE]
        accounts = odoo_v13.search_read(
            "res.partner.bank",
            [("partner_id", "in", batch_ids)],
            fields=[
                "id",
                "acc_number",
                "acc_holder_name",
                "partner_id",
                "bank_id",
                "company_id",
                "currency_id",
                "sequence",
            ],
        )
        all_bank_accounts.extend(accounts)

    print(f"  Cuentas bancarias en v13: {len(all_bank_accounts)}")

    # Filtrar las que ya están migradas
    to_migrate = [a for a in all_bank_accounts if a["id"] not in migrated_v13_ids]
    print(f"  Por migrar: {len(to_migrate)}")

    if not to_migrate:
        print("\n✅ Todas las cuentas bancarias ya están migradas.")
        return

    # 4. Cache de bancos (res.bank) — buscar por BIC o nombre
    print("\n[4/5] Preparando cache de bancos...")
    bank_cache = {}

    def resolve_bank_id(v13_bank):
        """Resuelve un bank_id de v13 a v18 buscando por BIC o nombre."""
        if not v13_bank:
            return False

        v13_bank_id = v13_bank[0]
        if v13_bank_id in bank_cache:
            return bank_cache[v13_bank_id]

        # Leer datos del banco en v13
        bank_v13 = odoo_v13.search_read(
            "res.bank",
            [("id", "=", v13_bank_id)],
            fields=["name", "bic"],
            limit=1,
        )

        if not bank_v13:
            bank_cache[v13_bank_id] = False
            return False

        bank_data = bank_v13[0]

        # Buscar en v18 por BIC primero (más preciso)
        if bank_data.get("bic"):
            bank_v18 = odoo_v18.search_read(
                "res.bank",
                [("bic", "=", bank_data["bic"])],
                fields=["id"],
                limit=1,
            )
            if bank_v18:
                bank_cache[v13_bank_id] = bank_v18[0]["id"]
                return bank_cache[v13_bank_id]

        # Si no, buscar por nombre
        if bank_data.get("name"):
            bank_v18 = odoo_v18.search_read(
                "res.bank",
                [("name", "=", bank_data["name"])],
                fields=["id"],
                limit=1,
            )
            if bank_v18:
                bank_cache[v13_bank_id] = bank_v18[0]["id"]
                return bank_cache[v13_bank_id]

        bank_cache[v13_bank_id] = False
        return False

    # 5. Migrar cuentas bancarias
    print("\n[5/5] Migrando cuentas bancarias...")
    migrated = 0
    skipped = 0
    errors = []

    for i, account in enumerate(to_migrate):
        try:
            v13_partner_id = account["partner_id"][0]
            v18_partner_id = partner_v13_to_v18.get(v13_partner_id)

            if not v18_partner_id:
                skipped += 1
                continue

            # Preparar valores
            vals = {
                "acc_number": account["acc_number"],
                "partner_id": v18_partner_id,
            }

            # Campos opcionales
            if account.get("acc_holder_name"):
                vals["acc_holder_name"] = account["acc_holder_name"]

            if account.get("sequence"):
                vals["sequence"] = account["sequence"]

            # Resolver banco
            bank_v18_id = resolve_bank_id(account.get("bank_id"))
            if bank_v18_id:
                vals["bank_id"] = bank_v18_id

            # Resolver moneda
            if account.get("currency_id"):
                currency_name = account["currency_id"][1]
                currency = odoo_v18.search_read(
                    "res.currency",
                    [("name", "=", currency_name)],
                    fields=["id"],
                    limit=1,
                )
                if currency:
                    vals["currency_id"] = currency[0]["id"]

            # Verificar si ya existe en v18 por acc_number + partner_id
            existing = odoo_v18.search_read(
                "res.partner.bank",
                [
                    ("acc_number", "=", account["acc_number"]),
                    ("partner_id", "=", v18_partner_id),
                ],
                fields=["id"],
                limit=1,
            )

            if existing:
                # Ya existe, solo registrar en tracking
                new_id = existing[0]["id"]
                print(
                    f"  ≡ Ya existe acc {account['acc_number']} -> v18 ID: {new_id} (tracking)"
                )
            else:
                # Crear en v18
                new_id = odoo_v18.create("res.partner.bank", vals)
                print(
                    f"  ✓ {account['acc_number']} (v13:{account['id']} -> v18:{new_id})"
                )

            # Registrar en migration.tracking
            odoo_v18.create(
                "migration.tracking",
                {
                    "name": f"res.partner.bank:{account['id']}",
                    "model_name": "res.partner.bank",
                    "v13_id": account["id"],
                    "v18_id": new_id,
                },
            )

            migrated += 1

        except Exception as e:
            error_msg = f"[{account['id']}] {account['acc_number']}: {str(e)[:100]}"
            errors.append(error_msg)
            print(f"  ✗ {account['acc_number']}: {str(e)[:80]}")

    # Resumen
    print("\n" + "=" * 70)
    print("RESUMEN")
    print("=" * 70)
    print(f"Total cuentas en v13 (contactos migrados): {len(all_bank_accounts)}")
    print(f"Ya migradas (previo): {len(migrated_v13_ids)}")
    print(f"Migradas ahora: {migrated}")
    print(f"Saltadas (partner no encontrado): {skipped}")
    print(f"Errores: {len(errors)}")

    if errors:
        print("\nPrimeros 10 errores:")
        for err in errors[:10]:
            print(f"  - {err}")


if __name__ == "__main__":
    migrate_bank_accounts()
