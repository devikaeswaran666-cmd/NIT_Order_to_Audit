def current_bom_items(db, product_id):
    version_id = db.execute(
        """
        SELECT id
        FROM bom_versions
        WHERE product_id = ? AND status = 'approved'
        ORDER BY version_number DESC
        LIMIT 1
        """,
        (product_id,),
    ).fetchone()
    if version_id is not None:
        return db.execute(
            """
            SELECT m.id AS raw_material_id, m.name, m.unit,
                   m.purchase_price_paise,
                   i.planned_quantity_milliunits,
                   v.expected_good_packets,
                   v.id AS bom_version_id,
                   v.version_number AS bom_version_number
            FROM bom_version_items i
            JOIN bom_versions v ON v.id = i.bom_version_id
            JOIN raw_materials m ON m.id = i.raw_material_id
            WHERE i.bom_version_id = ? AND m.active = 1
            ORDER BY m.name
            """,
            (version_id["id"],),
        ).fetchall()
    return db.execute(
        """
        SELECT m.id AS raw_material_id, m.name, m.unit,
               m.purchase_price_paise,
               b.planned_quantity_milliunits,
               b.expected_good_packets,
               NULL AS bom_version_id,
               NULL AS bom_version_number
        FROM bom_items b
        JOIN raw_materials m ON m.id = b.raw_material_id
        WHERE b.product_id = ? AND m.active = 1
        ORDER BY m.name
        """,
        (product_id,),
    ).fetchall()
