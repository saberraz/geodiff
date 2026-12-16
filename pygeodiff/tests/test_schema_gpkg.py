"""Check the database itself: a second GeoDiff diff ignores GeoPackage metadata."""

from contextlib import closing
from pathlib import Path
import shutil
import sqlite3

import pytest

from pygeodiff import GeoDiff, GeoDiffLibError
from .testutils import geodiff_test_dir


@pytest.fixture
def gd():
    return GeoDiff()


@pytest.fixture
def base(tmp_path):
    path = tmp_path / "base.gpkg"
    shutil.copyfile(Path(geodiff_test_dir()) / "base.gpkg", path)
    return str(path)


def sql(path, statement):
    with closing(sqlite3.connect(path)) as db, db:
        return db.execute(statement).fetchall()


def check_integrity(path):
    assert sql(path, "PRAGMA foreign_key_check") == []
    assert sql(path, "PRAGMA integrity_check") == [("ok",)]


def test_attribute_table_round_trip(gd, base, tmp_path):
    modified = str(tmp_path / "modified.gpkg")
    shutil.copyfile(base, modified)
    sql(modified, "CREATE TABLE codes(fid INTEGER PRIMARY KEY, label TEXT)")
    sql(modified, "INSERT INTO codes VALUES(1, '01'), (2, NULL)")
    sql(
        modified,
        "INSERT INTO gpkg_contents(table_name,data_type) VALUES('codes','attributes')",
    )
    sql(modified, "CREATE TABLE private_data(id INTEGER PRIMARY KEY)")
    change = str(tmp_path / "add.diff")
    inverse = str(tmp_path / "drop.diff")
    gd.create_changeset(base, modified, change)
    gd.invert_changeset(change, inverse)
    gd.apply_changeset(base, change)
    assert sql(base, "SELECT * FROM codes ORDER BY fid") == [(1, "01"), (2, None)]
    assert sql(
        base, "SELECT data_type FROM gpkg_contents WHERE table_name='codes'"
    ) == [("attributes",)]
    assert not sql(base, "SELECT 1 FROM gpkg_contents WHERE table_name='private_data'")
    sql(base, "CREATE TRIGGER local_codes AFTER INSERT ON codes BEGIN SELECT 1; END")
    gd.apply_changeset(base, inverse)
    assert not sql(
        base, "SELECT 1 FROM sqlite_master WHERE tbl_name IN ('codes','private_data')"
    )
    assert not sql(base, "SELECT 1 FROM gpkg_contents WHERE table_name='codes'")
    check_integrity(base)


def test_drop_indexed_layer(gd, base, tmp_path):
    source = str(Path(geodiff_test_dir()) / "modified_scheme" / "added_table.gpkg")
    target = str(tmp_path / "target.gpkg")
    shutil.copyfile(source, target)
    drop = str(tmp_path / "drop.diff")
    restore = str(tmp_path / "restore.diff")
    gd.create_changeset(target, base, drop)
    gd.invert_changeset(drop, restore)
    assert sql(
        target, "SELECT 1 FROM sqlite_master WHERE name='rtree_added_table_geometry'"
    )
    gd.apply_changeset(target, drop)
    for table in [
        "gpkg_contents",
        "gpkg_geometry_columns",
        "gpkg_extensions",
        "gpkg_ogr_contents",
    ]:
        assert not sql(target, f"SELECT * FROM {table} WHERE table_name='added_table'")
    assert not sql(
        target,
        "SELECT name FROM sqlite_master WHERE name GLOB 'rtree_added_table_geometry*'",
    )
    assert sql(target, "SELECT * FROM rtree_simple_geometry") == sql(
        base, "SELECT * FROM rtree_simple_geometry"
    )
    check_integrity(target)
    gd.apply_changeset(target, restore)
    assert sql(target, "SELECT * FROM added_table") == sql(
        source, "SELECT * FROM added_table"
    )
    assert sql(
        target,
        "SELECT type FROM pragma_table_info('added_table') WHERE name='geometry'",
    ) == [("POLYGON",)]
    check_integrity(target)


def test_mixed_column_changes_and_skip(gd, base, tmp_path):
    sql(
        base, 'CREATE TABLE labels(fid INTEGER PRIMARY KEY, "old name" TEXT, kept TEXT)'
    )
    sql(base, "INSERT INTO labels VALUES(1,'old','one'),(2,NULL,'two')")
    modified = str(tmp_path / "modified.gpkg")
    shutil.copyfile(base, modified)
    sql(modified, 'ALTER TABLE labels DROP COLUMN "old name"')
    sql(modified, 'ALTER TABLE labels ADD COLUMN "new name" INTEGER')
    sql(modified, 'UPDATE labels SET "new name"=42 WHERE fid=1')
    sql(modified, "DELETE FROM labels WHERE fid=2")
    sql(modified, "INSERT INTO labels VALUES(3,'three',NULL)")
    change = str(tmp_path / "columns.diff")
    inverse = str(tmp_path / "undo.diff")
    gd.create_changeset(base, modified, change)
    gd.invert_changeset(change, inverse)
    sql(
        base,
        "CREATE TABLE IF NOT EXISTS gpkg_data_columns(table_name TEXT, column_name TEXT)",
    )
    sql(
        base,
        "INSERT INTO gpkg_data_columns(table_name,column_name) VALUES('labels','old name'),('labels','kept')",
    )
    before = sql(base, "SELECT * FROM labels")
    gd.set_tables_to_skip(["labels"])
    gd.apply_changeset(base, change)
    assert sql(base, "SELECT * FROM labels") == before
    gd.set_tables_to_skip([])
    gd.apply_changeset(base, change)
    assert sql(base, "SELECT * FROM labels") == sql(modified, "SELECT * FROM labels")
    assert sql(
        base, "SELECT column_name FROM gpkg_data_columns WHERE table_name='labels'"
    ) == [("kept",)]
    assert sql(base, "PRAGMA table_info(labels)") == sql(
        modified, "PRAGMA table_info(labels)"
    )
    gd.apply_changeset(base, inverse)
    assert sql(base, "SELECT * FROM labels") == before
    check_integrity(base)


def test_key_after_dropped_column(gd, tmp_path):
    base = str(tmp_path / "before.sqlite")
    modified = str(tmp_path / "after.sqlite")
    sql(base, "CREATE TABLE t(note TEXT, fid INTEGER PRIMARY KEY, value TEXT)")
    sql(base, "INSERT INTO t VALUES('abc',42,'keep')")
    shutil.copyfile(base, modified)
    sql(modified, "ALTER TABLE t DROP COLUMN note")
    change = str(tmp_path / "change")
    gd.create_changeset(base, modified, change)
    gd.apply_changeset(base, change)
    assert sql(base, "SELECT * FROM t") == [(42, "keep")]


def test_reject_keyless_table(gd, base, tmp_path):
    modified = str(tmp_path / "modified.gpkg")
    shutil.copyfile(base, modified)
    sql(modified, "CREATE TABLE notes(body TEXT)")
    sql(modified, "INSERT INTO notes VALUES('must not disappear')")
    with pytest.raises(GeoDiffLibError):
        gd.create_changeset(base, modified, str(tmp_path / "change"))


def test_drop_schema_mismatch_rolls_back(gd, base, tmp_path):
    target = str(tmp_path / "target.gpkg")
    shutil.copyfile(base, target)
    sql(target, "CREATE TABLE a(fid INTEGER PRIMARY KEY)")
    sql(target, "INSERT INTO a VALUES(1)")
    sql(target, "CREATE TABLE b(fid INTEGER PRIMARY KEY)")
    change = str(tmp_path / "change")
    gd.create_changeset(target, base, change)
    sql(target, "ALTER TABLE b ADD COLUMN local TEXT")
    with pytest.raises(GeoDiffLibError):
        gd.apply_changeset(target, change)
    assert sql(target, "SELECT * FROM a") == [(1,)]
    assert sql(target, "SELECT name FROM pragma_table_info('b')") == [
        ("fid",),
        ("local",),
    ]


def test_gdal_new_projection(gd, base, tmp_path):
    ogr = pytest.importorskip("osgeo.ogr")
    osr = pytest.importorskip("osgeo.osr")
    modified = str(tmp_path / "projected.gpkg")
    shutil.copyfile(base, modified)
    db = ogr.Open(modified, 1)
    crs = osr.SpatialReference()
    crs.ImportFromEPSG(3857)
    layer = db.CreateLayer("survey", crs, ogr.wkbPoint)
    feature = ogr.Feature(layer.GetLayerDefn())
    feature.SetGeometry(ogr.CreateGeometryFromWkt("POINT (21 42)"))
    assert layer.CreateFeature(feature) == 0
    feature = layer = db = None

    change = str(tmp_path / "projected.diff")
    gd.create_changeset(base, modified, change)
    gd.apply_changeset(base, change)
    check_integrity(base)
    db = ogr.Open(base)
    layer = db.GetLayerByName("survey")
    assert layer.GetSpatialRef().GetAuthorityCode(None) == "3857"
    assert layer.GetExtent() == (21, 21, 42, 42)
    assert layer.GetFeatureCount() == 1


def test_concat_across_schema_changes(gd, base, tmp_path):
    previous = base
    changes = []
    for i, statements in enumerate(
        [
            [
                "CREATE TABLE sites(fid INTEGER PRIMARY KEY, label TEXT)",
                "INSERT INTO gpkg_contents(table_name,data_type) VALUES('sites','attributes')",
                "INSERT INTO sites VALUES(1,'old')",
            ],
            ["ALTER TABLE sites ADD COLUMN depth INTEGER", "UPDATE sites SET depth=5"],
            ["ALTER TABLE sites DROP COLUMN label"],
        ]
    ):
        modified = str(tmp_path / f"{i}.gpkg")
        shutil.copyfile(previous, modified)
        for statement in statements:
            sql(modified, statement)
        changes.append(str(tmp_path / f"{i}.diff"))
        gd.create_changeset(previous, modified, changes[-1])
        previous = modified
    combined = str(tmp_path / "combined")
    undo = str(tmp_path / "undo")
    gd.concat_changes(changes, combined)
    gd.invert_changeset(combined, undo)
    gd.apply_changeset(base, combined)
    assert sql(base, "SELECT fid, depth FROM sites") == [(1, 5)]
    assert sql(
        base, "SELECT data_type FROM gpkg_contents WHERE table_name='sites'"
    ) == [("attributes",)]
    gd.apply_changeset(base, undo)
    assert not sql(base, "SELECT 1 FROM sqlite_master WHERE name='sites'")
    check_integrity(base)


def test_incomplete_registration(gd, base, tmp_path):
    modified = str(tmp_path / "modified.gpkg")
    shutil.copyfile(base, modified)
    sql(modified, "CREATE TABLE codes(fid INTEGER PRIMARY KEY)")
    sql(
        modified,
        "INSERT INTO gpkg_contents(table_name,data_type) VALUES('codes','attributes')",
    )
    change = tmp_path / "change"
    gd.create_changeset(base, modified, str(change))
    # Cut the marker varint after its first byte.
    change.write_bytes(change.read_bytes()[: len(b"acodes\\0") + 1])
    with pytest.raises(GeoDiffLibError):
        gd.apply_changeset(base, str(change))
    assert not sql(base, "SELECT 1 FROM sqlite_master WHERE name='codes'")


def test_generated_column_rejected(gd, base, tmp_path):
    modified = str(tmp_path / "modified.gpkg")
    shutil.copyfile(base, modified)
    sql(
        modified,
        "CREATE TABLE t(fid INTEGER PRIMARY KEY, x INTEGER AS (fid+1), note TEXT)",
    )
    sql(modified, "INSERT INTO t VALUES(1,'keep')")
    with pytest.raises(GeoDiffLibError):
        gd.create_changeset(base, modified, str(tmp_path / "change"))
