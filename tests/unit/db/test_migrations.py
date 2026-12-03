import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config


def test_air_date_migration_with_fake_data(tmp_path) -> None:
    """
    Robustly test Alembic migration cd94beb4248b -> 8dbcde9fc7de and downgrade
    using simulated real database rows to ensure complete schema compatibility.
    """
    db_path = tmp_path / "test_migration_fake_data.db"
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    # 1. Upgrade to initial revision cd94beb4248b
    command.upgrade(alembic_cfg, "cd94beb4248b")

    # 2. Insert fake data representing user records before migration
    engine = sa.create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO series (id, library_name, name) VALUES ('1', 'Lib', 'Fake Show')"
            )
        )
        series_id = conn.execute(
            sa.text("SELECT id FROM series WHERE name='Fake Show'")
        ).scalar()

        conn.execute(
            sa.text(
                "INSERT INTO seasons (id, series_id, name) VALUES ('1', :series_id, 'Season 1')"
            ),
            {"series_id": series_id},
        )
        season_id = conn.execute(
            sa.text("SELECT id FROM seasons WHERE name='Season 1'")
        ).scalar()

        conn.execute(
            sa.text(
                "INSERT INTO episodes (id, season_id, name, path) VALUES ('1', :season_id, 'Ep 1', '/fake/path')"
            ),
            {"season_id": season_id},
        )

    # 3. Upgrade to our target revision 8dbcde9fc7de
    command.upgrade(alembic_cfg, "8dbcde9fc7de")

    # 4. Verify fake data preservation and confirm new columns exist
    with engine.connect() as conn:
        series_row = conn.execute(
            sa.text("SELECT name, first_air_date FROM series WHERE id='1'")
        ).fetchone()
        assert series_row[0] == "Fake Show"
        assert series_row[1] is None

        ep_row = conn.execute(
            sa.text("SELECT name, air_date FROM episodes WHERE id='1'")
        ).fetchone()
        assert ep_row[0] == "Ep 1"
        assert ep_row[1] is None

        conn.execute(
            sa.text("UPDATE series SET first_air_date='2025-01-01' WHERE id='1'")
        )
        conn.execute(sa.text("UPDATE episodes SET air_date='2025-01-02' WHERE id='1'"))
        conn.commit()

        updated_series = conn.execute(
            sa.text("SELECT first_air_date FROM series WHERE id='1'")
        ).scalar()
        assert updated_series == "2025-01-01"

    # 5. Verify downgrade functionality cleanly strips schema extensions while preserving core items
    command.downgrade(alembic_cfg, "cd94beb4248b")
    with engine.connect() as conn:
        with pytest.raises(sa.exc.OperationalError):
            conn.execute(sa.text("SELECT first_air_date FROM series")).fetchall()
        with pytest.raises(sa.exc.OperationalError):
            conn.execute(sa.text("SELECT air_date FROM episodes")).fetchall()

        assert (
            conn.execute(sa.text("SELECT name FROM series WHERE id='1'")).scalar()
            == "Fake Show"
        )

    engine.dispose()


def test_playback_position_migration_with_fake_data(tmp_path) -> None:
    """
    Robustly test Alembic migration 8dbcde9fc7de -> e5421f98bc12 and downgrade
    verifying preservation of existing fields and default NULL availability.
    """
    db_path = tmp_path / "test_migration_fake_data_pos.db"
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    # 1. Upgrade to previous revision 8dbcde9fc7de
    command.upgrade(alembic_cfg, "8dbcde9fc7de")

    # 2. Insert fake data representing user records before migration
    engine = sa.create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO series (id, library_name, name) VALUES ('1', 'Lib', 'Fake Series')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO seasons (id, series_id, name) VALUES ('1', '1', 'Season 1')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO episodes (id, season_id, name, path) VALUES ('1', '1', 'Ep 1', '/fake/path/pos')"
            )
        )

    # 3. Upgrade to our target revision e5421f98bc12
    command.upgrade(alembic_cfg, "e5421f98bc12")

    # 4. Verify fake data preservation and confirm new column exists
    with engine.connect() as conn:
        ep_row = conn.execute(
            sa.text("SELECT name, last_played_position FROM episodes WHERE id='1'")
        ).fetchone()
        assert ep_row[0] == "Ep 1"
        assert ep_row[1] is None

        conn.execute(
            sa.text("UPDATE episodes SET last_played_position=120 WHERE id='1'")
        )
        conn.commit()

        updated_pos = conn.execute(
            sa.text("SELECT last_played_position FROM episodes WHERE id='1'")
        ).scalar()
        assert updated_pos == 120

    # 5. Verify downgrade functionality cleanly strips the column
    command.downgrade(alembic_cfg, "8dbcde9fc7de")
    with engine.connect() as conn:
        with pytest.raises(sa.exc.OperationalError):
            conn.execute(
                sa.text("SELECT last_played_position FROM episodes")
            ).fetchall()

        assert (
            conn.execute(sa.text("SELECT name FROM episodes WHERE id='1'")).scalar()
            == "Ep 1"
        )

    engine.dispose()


def test_movies_table_migration_with_fake_data(tmp_path) -> None:
    """
    Robustly test Alembic migration e5421f98bc12 -> 1d504caf3889 and downgrade
    verifying creation and removal of the movies table.
    """
    db_path = tmp_path / "test_migration_fake_data_movies.db"
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    # 1. Upgrade to previous revision e5421f98bc12
    command.upgrade(alembic_cfg, "e5421f98bc12")

    # 2. Insert fake data representing user records before migration
    engine = sa.create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO series (id, library_name, name) VALUES ('1', 'Lib', 'Fake Series')"
            )
        )

    # 3. Upgrade to our target revision 1d504caf3889
    command.upgrade(alembic_cfg, "1d504caf3889")

    # 4. Verify new table exists and insert data
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO movies (id, library_name, name, path) VALUES ('1', 'Movies', 'Fake Movie', '/fake/movie.mp4')"
            )
        )

    with engine.connect() as conn:
        movie_row = conn.execute(
            sa.text("SELECT name, path FROM movies WHERE id='1'")
        ).fetchone()
        assert movie_row[0] == "Fake Movie"
        assert movie_row[1] == "/fake/movie.mp4"

    # 5. Verify downgrade functionality cleanly drops the table
    command.downgrade(alembic_cfg, "e5421f98bc12")
    with engine.connect() as conn:
        with pytest.raises(sa.exc.OperationalError):
            conn.execute(sa.text("SELECT * FROM movies")).fetchall()

        assert (
            conn.execute(sa.text("SELECT name FROM series WHERE id='1'")).scalar()
            == "Fake Series"
        )

    engine.dispose()


def test_episodes_runtime_migration_with_fake_data(tmp_path) -> None:
    """
    Robustly test Alembic migration 1d504caf3889 -> fa4ad8226f3a and downgrade
    verifying clean addition, nullability, update preservation, and column drop of runtime.
    """
    db_path = tmp_path / "test_migration_fake_data_runtime.db"
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    # 1. Upgrade to previous revision 1d504caf3889
    command.upgrade(alembic_cfg, "1d504caf3889")

    # 2. Insert fake data representing user records before migration
    engine = sa.create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO series (id, library_name, name) VALUES ('1', 'Lib', 'Fake Series')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO seasons (id, series_id, name) VALUES ('1', '1', 'Season 1')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO episodes (id, season_id, name, path) VALUES ('1', '1', 'Ep 1', '/fake/path/runtime')"
            )
        )

    # 3. Upgrade to our target revision fa4ad8226f3a
    command.upgrade(alembic_cfg, "fa4ad8226f3a")

    # 4. Verify fake data preservation and confirm new column exists as nullable
    with engine.connect() as conn:
        ep_row = conn.execute(
            sa.text("SELECT name, runtime FROM episodes WHERE id='1'")
        ).fetchone()
        assert ep_row[0] == "Ep 1"
        assert ep_row[1] is None

        conn.execute(sa.text("UPDATE episodes SET runtime=45 WHERE id='1'"))
        conn.commit()

        updated_runtime = conn.execute(
            sa.text("SELECT runtime FROM episodes WHERE id='1'")
        ).scalar()
        assert updated_runtime == 45

    # 5. Verify downgrade functionality cleanly strips the column
    command.downgrade(alembic_cfg, "1d504caf3889")
    with engine.connect() as conn:
        with pytest.raises(sa.exc.OperationalError):
            conn.execute(sa.text("SELECT runtime FROM episodes")).fetchall()

        assert (
            conn.execute(sa.text("SELECT name FROM episodes WHERE id='1'")).scalar()
            == "Ep 1"
        )

    engine.dispose()


def test_last_played_at_migration_with_fake_data(tmp_path) -> None:
    """
    Robustly test Alembic migration fa4ad8226f3a -> ce128c6d8aec and downgrade
    verifying clean addition, default value, update preservation, and column drop of last_played_at.
    """
    db_path = tmp_path / "test_migration_fake_data_last_played_at.db"
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    # 1. Upgrade to previous revision fa4ad8226f3a
    command.upgrade(alembic_cfg, "fa4ad8226f3a")

    # 2. Insert fake data representing user records before migration
    engine = sa.create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO series (id, library_name, name) VALUES ('1', 'Lib', 'Fake Series')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO seasons (id, series_id, name) VALUES ('1', '1', 'Season 1')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO episodes (id, season_id, name, path) VALUES ('1', '1', 'Ep 1', '/fake/path/lp_ep')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO movies (id, library_name, name, path) VALUES ('1', 'Movies', 'Fake Movie', '/fake/path/lp_mv')"
            )
        )

    # 3. Upgrade to our target revision ce128c6d8aec
    command.upgrade(alembic_cfg, "ce128c6d8aec")

    # 4. Verify fake data preservation and confirm new column exists with default 0
    with engine.connect() as conn:
        ep_row = conn.execute(
            sa.text("SELECT name, last_played_at FROM episodes WHERE id='1'")
        ).fetchone()
        assert ep_row[0] == "Ep 1"
        assert ep_row[1] == 0 or ep_row[1] is None

        mv_row = conn.execute(
            sa.text("SELECT name, last_played_at FROM movies WHERE id='1'")
        ).fetchone()
        assert mv_row[0] == "Fake Movie"
        assert mv_row[1] == 0 or mv_row[1] is None

        conn.execute(sa.text("UPDATE episodes SET last_played_at=12345 WHERE id='1'"))
        conn.execute(sa.text("UPDATE movies SET last_played_at=67890 WHERE id='1'"))
        conn.commit()

        assert (
            conn.execute(
                sa.text("SELECT last_played_at FROM episodes WHERE id='1'")
            ).scalar()
            == 12345
        )
        assert (
            conn.execute(
                sa.text("SELECT last_played_at FROM movies WHERE id='1'")
            ).scalar()
            == 67890
        )

    # 5. Verify downgrade functionality cleanly strips the column
    command.downgrade(alembic_cfg, "fa4ad8226f3a")
    with engine.connect() as conn:
        with pytest.raises(sa.exc.OperationalError):
            conn.execute(sa.text("SELECT last_played_at FROM episodes")).fetchall()
        with pytest.raises(sa.exc.OperationalError):
            conn.execute(sa.text("SELECT last_played_at FROM movies")).fetchall()

        assert (
            conn.execute(sa.text("SELECT name FROM episodes WHERE id='1'")).scalar()
            == "Ep 1"
        )
        assert (
            conn.execute(sa.text("SELECT name FROM movies WHERE id='1'")).scalar()
            == "Fake Movie"
        )

    engine.dispose()


def test_settings_to_db_migration(tmp_path) -> None:
    """Test seeding from config.json to app_config/app_secrets/series tables during alembic migration."""
    import json

    fake_home = tmp_path / "fake_home"
    config_file = fake_home / ".config" / "lan-streamer" / "config.json"
    config_file.parent.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test_migration_settings.db"

    with open(config_file, "w") as f:
        json.dump(
            {
                "root_dirs": ["/old/path"],
                "tvdb_api_key": "old_tvdb_key",
                "jellyfin_url": "http://jellyfin",
                "jellyfin_api_key": "jf_key",
                "libraries": {"OldLib": ["/some/path"]},
                "series_preferences": {
                    "TV:Breaking Bad": {
                        "hide_missing_future": True,
                        "display_group_id": "group1",
                    }
                },
            },
            f,
        )

    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    # 90c0fcb92ee7 is one of the heads before our settings migration. We need to merge them.
    # Actually, we can upgrade to 90c0fcb92ee7 then migrate.
    command.upgrade(alembic_cfg, "90c0fcb92ee7")

    # Insert a dummy series representing TV:Breaking Bad to check back-fill
    engine = sa.create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO series (id, library_name, name) VALUES ('1', 'TV', 'Breaking Bad')"
            )
        )

    from unittest.mock import patch

    with patch("pathlib.Path.home", return_value=fake_home):
        command.upgrade(alembic_cfg, "a1b2c3d4e5f6")

    # Verify the database has migrated settings
    with engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT key, value FROM app_config")).fetchall()
        cfg_dict = dict(rows)
        libraries = json.loads(cfg_dict["libraries"])
        assert libraries["OldLib"]["paths"] == ["/some/path"]
        assert libraries["OldLib"]["type"] == "tv"

        secrets = conn.execute(
            sa.text("SELECT secret_type, secret FROM app_secrets")
        ).fetchall()
        sec_dict = {r[0]: json.loads(r[1]) for r in secrets}
        assert sec_dict["jellyfin"]["url"] == "http://jellyfin"
        assert sec_dict["jellyfin"]["api_key"] == "jf_key"
        assert sec_dict["tmdb"]["api_key"] == "old_tvdb_key"

        series_pref = conn.execute(
            sa.text(
                "SELECT pref_hide_missing_future, pref_display_group_id FROM series WHERE name='Breaking Bad'"
            )
        ).fetchone()
        assert series_pref[0] == 1 or series_pref[0] is True
        assert series_pref[1] == "group1"

    engine.dispose()


def test_scanned_directories_migration(tmp_path) -> None:
    """Robustly test Alembic migration 36e082ff742e -> 0def24d4a3b4 and downgrade

    verifying table creation, data persistence, and downgrade safety.
    """
    db_path = tmp_path / "test_migration_scanned_directories.db"
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    # 1. Upgrade to previous revision 36e082ff742e
    command.upgrade(alembic_cfg, "36e082ff742e")

    # 2. Insert fake data
    engine = sa.create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO series (id, library_name, name) VALUES ('1', 'Lib', 'Fake Series')"
            )
        )

    # 3. Upgrade to target revision 0def24d4a3b4
    command.upgrade(alembic_cfg, "0def24d4a3b4")

    # 4. Verify table exists and existing series data is preserved
    with engine.connect() as conn:
        series_name = conn.execute(
            sa.text("SELECT name FROM series WHERE id='1'")
        ).scalar()
        assert series_name == "Fake Series"

        # Check table and column existence by inserting and reading
        conn.execute(
            sa.text(
                "INSERT INTO scanned_directories (path, last_scanned_mtime) VALUES ('/fake/dir', 12345.6)"
            )
        )
        conn.commit()

        record = conn.execute(
            sa.text(
                "SELECT path, last_scanned_mtime FROM scanned_directories WHERE path='/fake/dir'"
            )
        ).fetchone()
        assert record[0] == "/fake/dir"
        assert abs(record[1] - 12345.6) < 0.001

    # 5. Verify downgrade functionality drops the table
    command.downgrade(alembic_cfg, "36e082ff742e")
    with engine.connect() as conn:
        with pytest.raises(sa.exc.OperationalError):
            conn.execute(sa.text("SELECT * FROM scanned_directories")).fetchall()

        # Existing series still preserved
        series_name = conn.execute(
            sa.text("SELECT name FROM series WHERE id='1'")
        ).scalar()
        assert series_name == "Fake Series"

    engine.dispose()


def test_backfill_missing_air_date_migration(tmp_path) -> None:
    """Test Alembic migration c4d5e6f7a8b9 -> 75eb11852329 backfills missing dates from date_added."""
    import uuid

    db_path = tmp_path / "test_migration_backfill_air_date.db"
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    command.upgrade(alembic_cfg, "c4d5e6f7a8b9")

    series_id = uuid.uuid4().bytes
    season_id = uuid.uuid4().bytes
    ep_null_id = uuid.uuid4().bytes
    ep_empty_id = uuid.uuid4().bytes
    ep_set_id = uuid.uuid4().bytes
    ep_placeholder_id = uuid.uuid4().bytes
    movie_zero_id = uuid.uuid4().bytes
    movie_set_id = uuid.uuid4().bytes

    engine = sa.create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO series (id, name) VALUES (:id, 'Backfill Show')"),
            {"id": series_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO seasons (id, series_id, name) VALUES (:id, :series_id, 'Season 1')"
            ),
            {"id": season_id, "series_id": series_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO episodes (id, season_id, name, air_date, date_added) "
                "VALUES (:id, :season_id, 'Ep Null', NULL, 1700000000)"
            ),
            {"id": ep_null_id, "season_id": season_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO episodes (id, season_id, name, air_date, date_added) "
                "VALUES (:id, :season_id, 'Ep Empty', '', 1700000000)"
            ),
            {"id": ep_empty_id, "season_id": season_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO episodes (id, season_id, name, air_date, date_added) "
                "VALUES (:id, :season_id, 'Ep Set', '2020-05-01', 1700000000)"
            ),
            {"id": ep_set_id, "season_id": season_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO episodes (id, season_id, name, air_date, date_added) "
                "VALUES (:id, :season_id, 'Ep Placeholder', NULL, 0)"
            ),
            {"id": ep_placeholder_id, "season_id": season_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO movies (id, name, year, date_added) "
                "VALUES (:id, 'Movie Zero', 0, 1700000000)"
            ),
            {"id": movie_zero_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO movies (id, name, year, date_added) "
                "VALUES (:id, 'Movie Set', 1999, 1700000000)"
            ),
            {"id": movie_set_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO smart_row_cache "
                "(id, config_hash, sort_order, item_type, series_id, date_added, air_date, watched_count, total_count, last_played_at, updated_at) "
                "VALUES (:id, 'h1', 0, 'series', :series_id, 1700000000, NULL, 0, 1, 0, 0)"
            ),
            {"id": uuid.uuid4().bytes, "series_id": series_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO smart_row_cache "
                "(id, config_hash, sort_order, item_type, movie_id, date_added, air_date, watched_count, total_count, last_played_at, updated_at) "
                "VALUES (:id, 'h1', 1, 'movie', :movie_id, 1700000000, '', 0, 1, 0, 0)"
            ),
            {"id": uuid.uuid4().bytes, "movie_id": movie_zero_id},
        )

    command.upgrade(alembic_cfg, "75eb11852329")

    with engine.connect() as conn:
        assert (
            conn.execute(
                sa.text("SELECT air_date FROM episodes WHERE id = :id"),
                {"id": ep_null_id},
            ).scalar()
            == "2023-11-14"
        )
        assert (
            conn.execute(
                sa.text("SELECT air_date FROM episodes WHERE id = :id"),
                {"id": ep_empty_id},
            ).scalar()
            == "2023-11-14"
        )
        assert (
            conn.execute(
                sa.text("SELECT air_date FROM episodes WHERE id = :id"),
                {"id": ep_set_id},
            ).scalar()
            == "2020-05-01"
        )
        assert (
            conn.execute(
                sa.text("SELECT air_date FROM episodes WHERE id = :id"),
                {"id": ep_placeholder_id},
            ).scalar()
            is None
        )
        assert (
            conn.execute(
                sa.text("SELECT year FROM movies WHERE id = :id"),
                {"id": movie_zero_id},
            ).scalar()
            == 2023
        )
        assert (
            conn.execute(
                sa.text("SELECT year FROM movies WHERE id = :id"),
                {"id": movie_set_id},
            ).scalar()
            == 1999
        )
        assert (
            conn.execute(
                sa.text("SELECT air_date FROM smart_row_cache WHERE series_id = :id"),
                {"id": series_id},
            ).scalar()
            == "2023-11-14"
        )
        assert (
            conn.execute(
                sa.text("SELECT air_date FROM smart_row_cache WHERE movie_id = :id"),
                {"id": movie_zero_id},
            ).scalar()
            == "2023"
        )

    command.downgrade(alembic_cfg, "c4d5e6f7a8b9")
    engine.dispose()


def test_add_movie_collection_fields_migration(tmp_path) -> None:
    """Upgrade to c3325cfe693f adds collection columns without losing existing movies."""
    db_path = tmp_path / "test_movie_collections.db"
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    command.upgrade(alembic_cfg, "07b371bb950f")

    engine = sa.create_engine(f"sqlite:///{db_path}")
    movie_id = b"movie_col_test01"
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO movies (id, library_name, name, tmdb_identifier, year) "
                "VALUES (:id, 'Movies', 'Dune', '438631', 2021)"
            ),
            {"id": movie_id},
        )

    command.upgrade(alembic_cfg, "c3325cfe693f")

    with engine.begin() as conn:
        inspector = sa.inspect(conn)
        movie_columns = {col["name"] for col in inspector.get_columns("movies")}
        assert "collection_identifier" in movie_columns
        assert "collection_name" in movie_columns

        row = conn.execute(
            sa.text(
                "SELECT name, tmdb_identifier, year, collection_identifier, collection_name "
                "FROM movies WHERE id = :id"
            ),
            {"id": movie_id},
        ).fetchone()
        assert row == ("Dune", "438631", 2021, None, None)

        conn.execute(
            sa.text(
                "UPDATE movies SET collection_identifier = 726871, "
                "collection_name = 'Dune Collection' WHERE id = :id"
            ),
            {"id": movie_id},
        )
        updated = conn.execute(
            sa.text(
                "SELECT collection_identifier, collection_name FROM movies WHERE id = :id"
            ),
            {"id": movie_id},
        ).fetchone()
        assert updated == (726871, "Dune Collection")

    command.downgrade(alembic_cfg, "07b371bb950f")
    with engine.connect() as conn:
        inspector = sa.inspect(conn)
        movie_columns = {col["name"] for col in inspector.get_columns("movies")}
        assert "collection_identifier" not in movie_columns
        assert "collection_name" not in movie_columns
        assert (
            conn.execute(
                sa.text("SELECT name FROM movies WHERE id = :id"),
                {"id": movie_id},
            ).scalar()
            == "Dune"
        )
    engine.dispose()


def test_add_custom_collections_tables_migration(tmp_path) -> None:
    """Upgrade to 6185cb090874 creates custom_collections and custom_collection_items."""
    db_path = tmp_path / "test_custom_collections_mig.db"
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    command.upgrade(alembic_cfg, "c3325cfe693f")

    engine = sa.create_engine(f"sqlite:///{db_path}")
    movie_id = b"movie_cust_col01"
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO movies (id, library_name, name, year) "
                "VALUES (:id, 'Movies', 'Blade Runner', 1982)"
            ),
            {"id": movie_id},
        )

    command.upgrade(alembic_cfg, "6185cb090874")

    with engine.begin() as conn:
        inspector = sa.inspect(conn)
        tables = set(inspector.get_table_names())
        assert "custom_collections" in tables
        assert "custom_collection_items" in tables

        collection_id = b"cust_col_uuid_01"
        item_id = b"cust_item_uuid01"
        conn.execute(
            sa.text(
                "INSERT INTO custom_collections (id, name, created_at) "
                "VALUES (:id, 'Sci-Fi Classics', 1700000000)"
            ),
            {"id": collection_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO custom_collection_items (id, collection_id, movie_id, sort_order) "
                "VALUES (:id, :cid, :mid, 0)"
            ),
            {"id": item_id, "cid": collection_id, "mid": movie_id},
        )
        count = conn.execute(
            sa.text("SELECT COUNT(*) FROM custom_collection_items")
        ).scalar()
        assert count == 1

    command.downgrade(alembic_cfg, "c3325cfe693f")
    with engine.connect() as conn:
        inspector = sa.inspect(conn)
        tables = set(inspector.get_table_names())
        assert "custom_collections" not in tables
        assert "custom_collection_items" not in tables
        assert (
            conn.execute(
                sa.text("SELECT name FROM movies WHERE id = :id"),
                {"id": movie_id},
            ).scalar()
            == "Blade Runner"
        )
    engine.dispose()


def test_add_extended_movie_tmdb_fields_migration(tmp_path):
    """Upgrading to f9719f7738eb adds the 8 extended TMDB movie columns and downgrading drops them cleanly."""
    db_file = tmp_path / "extended_movie_fields.db"
    db_url = f"sqlite:///{db_file}"

    alembic_configuration = Config("alembic.ini")
    alembic_configuration.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(alembic_configuration, "6185cb090874")

    engine = sa.create_engine(db_url)
    movie_identifier = b"movie_ext_tmdb01"
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO movies (id, library_name, name, year) "
                "VALUES (:id, 'Movies', 'Arrival', 2016)"
            ),
            {"id": movie_identifier},
        )

    command.upgrade(alembic_configuration, "f9719f7738eb")

    expected_columns = {
        "imdb_identifier",
        "origin_country",
        "status",
        "budget",
        "revenue",
        "content_rating",
        "recommendations_json",
        "similar_movies_json",
    }
    with engine.begin() as connection:
        inspector = sa.inspect(connection)
        movie_columns = {column["name"] for column in inspector.get_columns("movies")}
        assert expected_columns.issubset(movie_columns)
        connection.execute(
            sa.text(
                "UPDATE movies SET imdb_identifier = :imdb_identifier, "
                "origin_country = :origin_country, status = :status, "
                "budget = :budget, revenue = :revenue, content_rating = :content_rating, "
                "recommendations_json = :recommendations_json, "
                "similar_movies_json = :similar_movies_json WHERE id = :id"
            ),
            {
                "id": movie_identifier,
                "imdb_identifier": "tt2543164",
                "origin_country": "US",
                "status": "Released",
                "budget": 47000000,
                "revenue": 203388186,
                "content_rating": "PG-13",
                "recommendations_json": '[{"id": 335984, "title": "Blade Runner 2049"}]',
                "similar_movies_json": '[{"id": 157336, "title": "Interstellar"}]',
            },
        )
        row = (
            connection.execute(
                sa.text(
                    "SELECT name, imdb_identifier, origin_country, status, budget, "
                    "revenue, content_rating, recommendations_json, similar_movies_json "
                    "FROM movies WHERE id = :id"
                ),
                {"id": movie_identifier},
            )
            .mappings()
            .one()
        )
        assert row["name"] == "Arrival"
        assert row["imdb_identifier"] == "tt2543164"
        assert row["origin_country"] == "US"
        assert row["status"] == "Released"
        assert row["budget"] == 47000000
        assert row["revenue"] == 203388186
        assert row["content_rating"] == "PG-13"
        assert "Blade Runner 2049" in row["recommendations_json"]
        assert "Interstellar" in row["similar_movies_json"]

    command.downgrade(alembic_configuration, "6185cb090874")
    with engine.connect() as connection:
        inspector = sa.inspect(connection)
        movie_columns = {column["name"] for column in inspector.get_columns("movies")}
        assert expected_columns.isdisjoint(movie_columns)
        assert (
            connection.execute(
                sa.text("SELECT name FROM movies WHERE id = :id"),
                {"id": movie_identifier},
            ).scalar()
            == "Arrival"
        )
    engine.dispose()


def test_add_remote_media_fields_to_media_cast_migration(tmp_path):
    """Upgrading to aec1a23564a1 adds remote media columns on media_cast and downgrading drops them."""
    db_file = tmp_path / "media_cast_remote_fields.db"
    db_url = f"sqlite:///{db_file}"

    alembic_configuration = Config("alembic.ini")
    alembic_configuration.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(alembic_configuration, "f9719f7738eb")

    engine = sa.create_engine(db_url)
    person_identifier = b"person_cast_0001"
    cast_identifier = b"mediacast_000001"
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO people (id, name, updated_at) "
                "VALUES (:id, :name, :updated_at)"
            ),
            {"id": person_identifier, "name": "Adam Scott", "updated_at": 0},
        )

    command.upgrade(alembic_configuration, "aec1a23564a1")

    expected_columns = {
        "library_name",
        "media_type",
        "media_title",
        "media_tmdb_identifier",
        "poster_path",
    }
    with engine.begin() as connection:
        inspector = sa.inspect(connection)
        cast_columns = {
            column["name"] for column in inspector.get_columns("media_cast")
        }
        assert expected_columns.issubset(cast_columns)
        connection.execute(
            sa.text(
                "INSERT INTO media_cast (id, person_id, role, sort_order, "
                "library_name, media_type, media_title, media_tmdb_identifier, poster_path) "
                "VALUES (:id, :person_id, :role, :sort_order, "
                ":library_name, :media_type, :media_title, :media_tmdb_identifier, :poster_path)"
            ),
            {
                "id": cast_identifier,
                "person_id": person_identifier,
                "role": "actor",
                "sort_order": 0,
                "library_name": "Remote TV",
                "media_type": "series",
                "media_title": "Severance",
                "media_tmdb_identifier": "95396",
                "poster_path": "/tmp/severance.jpg",
            },
        )
        row = (
            connection.execute(
                sa.text(
                    "SELECT library_name, media_type, media_title, media_tmdb_identifier, poster_path "
                    "FROM media_cast WHERE id = :id"
                ),
                {"id": cast_identifier},
            )
            .mappings()
            .one()
        )
        assert row["library_name"] == "Remote TV"
        assert row["media_type"] == "series"
        assert row["media_title"] == "Severance"
        assert row["media_tmdb_identifier"] == "95396"
        assert row["poster_path"] == "/tmp/severance.jpg"

    command.downgrade(alembic_configuration, "f9719f7738eb")
    with engine.connect() as connection:
        inspector = sa.inspect(connection)
        cast_columns = {
            column["name"] for column in inspector.get_columns("media_cast")
        }
        assert expected_columns.isdisjoint(cast_columns)
        assert (
            connection.execute(
                sa.text("SELECT name FROM people WHERE id = :id"),
                {"id": person_identifier},
            ).scalar()
            == "Adam Scott"
        )
    engine.dispose()
