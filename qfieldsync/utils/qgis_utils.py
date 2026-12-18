"""
/***************************************************************************
 QFieldSync
                              -------------------
        begin                : 2016
        copyright            : (C) 2016 by OPENGIS.ch
        email                : info@opengis.ch
 ***************************************************************************/

/***************************************************************************
 *                                                                         *
 *   This program is free software; you can redistribute it and/or modify  *
 *   it under the terms of the GNU General Public License as published by  *
 *   the Free Software Foundation; either version 2 of the License, or     *
 *   (at your option) any later version.                                   *
 *                                                                         *
 ***************************************************************************/
"""

from pathlib import Path

from libqfieldsync.project import ProjectConfig
from libqfieldsync.project_storage import postgres_id, resource_root
from libqfieldsync.utils.exceptions import NoProjectFoundError
from libqfieldsync.utils.file_utils import (
    copy_attachments,
    get_project_in_folder,
    import_file_checksum,
)
from libqfieldsync.utils.qgis import open_project
from qgis.core import Qgis, QgsProject


def import_checksums_of_project(dirname: str) -> list[str]:
    project = QgsProject.instance()
    qgs_file = get_project_in_folder(dirname)
    open_project(qgs_file)
    original_project_path = ProjectConfig(project).original_project_path
    open_project(original_project_path)
    return ProjectConfig(project).imported_files_checksums


def synchronize_postgres(folder, editing, directories):
    """Use the open PostgreSQL project as the trusted return destination."""
    project = QgsProject.instance()
    package = get_project_in_folder(str(folder))
    probe = QgsProject()
    read_flags = (
        Qgis.ProjectReadFlag.DontResolveLayers
        if Qgis.versionInt() >= 32600
        else QgsProject.ReadFlag.FlagDontResolveLayers
    )
    if not probe.read(package, read_flags):
        raise NoProjectFoundError("Cannot read the field project.")
    expected = ProjectConfig(probe).original_postgres_id
    if not expected and not postgres_id(project):
        return False
    if not expected or expected != postgres_id(project):
        raise NoProjectFoundError(
            "Open the original project before synchronizing this package."
        )
    if project.isDirty() or any(
        layer.isEditable() for layer in project.mapLayers().values()
    ):
        raise NoProjectFoundError(
            "Save the project and finish editing before synchronization."
        )

    uri = project.fileName()
    checksum = import_file_checksum(str(folder))
    if not checksum:
        raise NoProjectFoundError("Missing offline database.")
    root = resource_root(project)
    attachments = [Path(d) for d in directories if (folder / d).is_dir()]
    if attachments and not root:
        raise NoProjectFoundError(
            "Set an absolute project home directory for attachments."
        )
    if any(d.is_absolute() or ".." in d.parts or not d.parts for d in attachments):
        raise NoProjectFoundError("Invalid attachment directory.")
    if not probe.read(uri, read_flags):
        raise NoProjectFoundError("Cannot read the PostgreSQL project.")
    if checksum in ProjectConfig(probe).imported_files_checksums:
        raise NoProjectFoundError("This package has already been synchronized.")

    warnings = []

    def on_warning(title, message):
        warnings.append(message)

    try:
        if not project.read(package) or not editing.isOfflineProject():
            raise NoProjectFoundError("Cannot open the offline project.")
        editing.warning.connect(on_warning)
        try:
            editing.synchronize(True)
        finally:
            editing.warning.disconnect(on_warning)
        if warnings or editing.isOfflineProject():
            raise NoProjectFoundError(
                "Synchronization incomplete. Check the QGIS log before retrying."
            )
    finally:
        if not project.read(uri):
            raise NoProjectFoundError(
                "Could not reopen the PostgreSQL project. Verify edits before retrying."
            )

    config = ProjectConfig(project)
    config.imported_files_checksums = sorted(
        set(
            config.imported_files_checksums
            + [checksum, import_file_checksum(str(folder)) or checksum]
        )
    )
    if not project.write():
        raise NoProjectFoundError(
            "Edits applied but import history could not be saved. Do not reimport."
        )
    try:
        for directory in attachments:
            copy_attachments(folder, root, directory)
    except OSError as error:
        raise NoProjectFoundError(
            "Edits applied. Copy attachments manually before removing the package."
        ) from error
    return True
