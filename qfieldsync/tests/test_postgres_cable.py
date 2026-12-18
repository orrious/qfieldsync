"""Set QFS_POSTGIS_TEST_PORT to a disposable local PostGIS instance with trust auth."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

from libqfieldsync.offline_converter import OfflineConverter
from libqfieldsync.offliners import QgisCoreOffliner
from libqfieldsync.utils.exceptions import NoProjectFoundError
from qgis.core import QgsOfflineEditing, QgsProject, QgsVectorLayer
from qgis.testing import start_app, unittest

from qfieldsync.utils.qgis_utils import synchronize_postgres

start_app(cleanup=False)


@unittest.skipUnless(os.getenv("QFS_POSTGIS_TEST_PORT"), "Requires disposable PostGIS")
class PostgresCableTest(unittest.TestCase):
    def test_round_trip(self):
        import psycopg2

        port = int(os.environ["QFS_POSTGIS_TEST_PORT"])
        schema = "qfs_" + uuid4().hex
        conn = psycopg2.connect(
            host="127.0.0.1", port=port, user="postgres", dbname="postgres"
        )
        conn.autocommit = True
        self.addCleanup(conn.close)
        cursor = conn.cursor()
        cursor.execute(f"CREATE SCHEMA {schema}")
        self.addCleanup(cursor.execute, f"DROP SCHEMA {schema} CASCADE")
        cursor.execute(
            f"CREATE TABLE {schema}.points(id serial PRIMARY KEY, label text, geom geometry(Point,4326))"
        )
        cursor.execute(
            f"INSERT INTO {schema}.points(label,geom) VALUES ('before',ST_SetSRID(ST_Point(1,1),4326))"
        )
        project = QgsProject.instance()
        project.clear()
        self.addCleanup(project.clear)
        uri = f"postgresql://postgres:SecretMarker@127.0.0.1:{port}?dbname=postgres&schema={schema}&project=Test%20Project"
        layer = QgsVectorLayer(
            f"""dbname='postgres' host=127.0.0.1 port={port} user='postgres' key='id' srid=4326 type=Point table="{schema}"."points" (geom)""",
            "points",
            "postgres",
        )
        self.assertTrue(layer.isValid())
        layer.setCustomProperty("QFieldSync/action", "offline")
        project.addMapLayer(layer)
        self.assertTrue(project.write(uri))
        self.assertTrue(project.read(uri))
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            package = folder / "field.qgz"
            project.setTitle("Unsaved title")
            OfflineConverter(
                project,
                str(package),
                "POLYGON((0 0,0 2,2 2,2 0,0 0))",
                "EPSG:4326",
                [],
                QgisCoreOffliner(),
            ).convert()
            self.assertEqual(project.fileName(), uri)
            self.assertEqual(project.title(), "Unsaved title")
            self.assertTrue(project.isDirty())
            with ZipFile(package) as archive:
                for name in archive.namelist():
                    self.assertNotIn(b"SecretMarker", archive.read(name))
            self.assertTrue(project.read(str(package)))
            layer = project.mapLayersByName("points")[0]
            self.assertEqual(layer.providerType(), "ogr")
            self.assertTrue(layer.startEditing())
            feature = next(layer.getFeatures())
            self.assertTrue(
                layer.changeAttributeValue(
                    feature.id(), layer.fields().indexOf("label"), "after"
                )
            )
            self.assertTrue(layer.commitChanges())
            project.clear()
            with self.assertRaisesRegex(NoProjectFoundError, "original project"):
                synchronize_postgres(folder, QgsOfflineEditing(), [])
            cursor.execute(f"SELECT label FROM {schema}.points")
            self.assertEqual(cursor.fetchone(), ("before",))
            self.assertTrue(project.read(uri))
            self.assertTrue(synchronize_postgres(folder, QgsOfflineEditing(), []))
            self.assertEqual(project.fileName(), uri)
            cursor.execute(f"SELECT label FROM {schema}.points")
            self.assertEqual(cursor.fetchone(), ("after",))
            with self.assertRaisesRegex(
                NoProjectFoundError, "already been synchronized"
            ):
                synchronize_postgres(folder, QgsOfflineEditing(), [])
