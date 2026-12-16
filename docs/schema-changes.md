# Schema changes

Geodiff supports diffing databases with different schemata. It identifies table
and column additions/deletions.

Columns are identified by their index as well as their name, and are added and
dropped at a specific index, so that applying a diff reproduces the column order
of the modified database.

Tables and columns are always created empty and any data present in the
database is recreated manually via `INSERT`/`UPDATE` entries, written after the
schema change entry. Likewise, deletion entries expect the table/column to be
empty, so `DELETE`/`UPDATE` entries clearing the data are written beforehand.
This simplifies inverting and rebasing, since the schema change entries work
separately from e.g. the ID renaming machinery.

## Limitations and pitfalls

Since we only look at the final state of the database, default values in
columns are not supported. Any default specified during creation of the column
will be simulated by an `UPDATE` for each row. This means that only the rows
present in the modified database will get the "default" value, and the default
won't be propagated when the diff is applied onto base.

Renaming columns is supported only as a deletion & addition. This has similar
pitfalls to the default values - on rebase, values in the second database won't
be moved. Same with renaming tables.

The intermediate states created by applying the resulting diff (e.g. "nulling
out" column before dropping it) may conflict with database constraints.

Adding a column somewhere else than at the end of the column list is not always
possible without modifying the database around it (e.g. dropping constraints).
We currently don't do that and just fail if a column addition is not easily
possible.

## SQLite and GeoPackage

Use tables with primary keys and nullable, ordinary attribute columns for
schema edits. GeoDiff rejects schema changes on tables without keys or with
generated or hidden columns. Adding or removing a primary key or geometry
column on an existing layer is unsupported. Removing a populated NOT NULL
column cannot clear its contents, and adding NOT NULL columns is unsupported.

A new feature layer gets entries in `gpkg_contents` and
`gpkg_geometry_columns`. Bounds start as NULL so readers can compute them
from the actual geometries. Registered attributes tables retain their
registration. Ordinary auxiliary SQLite tables remain unregistered.
New spatial references and attributes registrations use an
[extension to the changeset format](changeset-format.md#optional-geopackage-registration).
All clients and servers reading those changesets need support for it.

Dropping a layer removes its GeoPackage registrations, GDAL count cache and
standard RTree. Dropping a column removes its column metadata references.
Inversion restores rows and core layer registrations. It does not reconstruct
custom triggers, indexes (including optional RTrees), arbitrary constraints,
descriptions or extension metadata. Spatial reference records can be shared
and are retained when a layer is removed. Raster and tile schema changes are
outside this workflow.
