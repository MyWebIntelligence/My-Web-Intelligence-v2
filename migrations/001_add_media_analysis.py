"""
Migration pour ajouter les champs d'analyse média
"""

from mwi import model

def upgrade():
    """
    Ajoute les colonnes d'analyse média à la table Media
    """
    print("Starting media analysis migration...")
    
    with model.DB.atomic():
        # Vérifier si les colonnes existent déjà
        cursor = model.DB.execute_sql("PRAGMA table_info(media)")
        existing_columns = [row[1] for row in cursor.fetchall()]
        
        columns_to_add = [
            ('width', 'INTEGER'),
            ('height', 'INTEGER'),
            ('file_size', 'INTEGER'),
            ('format', 'VARCHAR(10)'),
            ('color_mode', 'VARCHAR(10)'),
            ('dominant_colors', 'TEXT'),
            ('has_transparency', 'BOOLEAN'),
            ('aspect_ratio', 'REAL'),
            ('exif_data', 'TEXT'),
            ('image_hash', 'VARCHAR(64)'),
            ('analyzed_at', 'DATETIME'),
            ('analysis_error', 'TEXT')
        ]
        
        # Ajouter seulement les colonnes manquantes
        for column_name, column_type in columns_to_add:
            if column_name not in existing_columns:
                print(f"Adding column: {column_name}")
                model.DB.execute_sql(f'''
                    ALTER TABLE media 
                    ADD COLUMN {column_name} {column_type} DEFAULT NULL
                ''')
            else:
                print(f"Column {column_name} already exists, skipping...")
        
        # Index pour optimiser les requêtes
        print("Creating indexes...")
        indexes_to_create = [
            "CREATE INDEX IF NOT EXISTS idx_media_size ON media(file_size)",
            "CREATE INDEX IF NOT EXISTS idx_media_dimensions ON media(width, height)",
            "CREATE INDEX IF NOT EXISTS idx_media_hash ON media(image_hash)",
            "CREATE INDEX IF NOT EXISTS idx_media_analyzed ON media(analyzed_at)"
        ]
        
        for index_sql in indexes_to_create:
            model.DB.execute_sql(index_sql)
        
    print("Media analysis migration completed successfully")

def downgrade():
    """
    Supprime les colonnes d'analyse média
    """
    print("Reverting media analysis migration...")
    
    # SQLite ne supporte pas DROP COLUMN directement
    # Il faut recréer la table
    with model.DB.atomic():
        model.DB.execute_sql('''
            CREATE TABLE media_backup AS 
            SELECT id, expression_id, url, type 
            FROM media
        ''')
        model.DB.execute_sql('DROP TABLE media')
        model.DB.execute_sql('''
            CREATE TABLE media AS 
            SELECT * FROM media_backup
        ''')
        model.DB.execute_sql('DROP TABLE media_backup')
    
    print("Media analysis migration reverted")
