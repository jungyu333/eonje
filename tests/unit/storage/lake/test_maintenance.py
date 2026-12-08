"""orphan_kinds: counts orphan file paths by where they sat in an Iceberg table folder.

Plain Python, no Spark. The procedures that find the paths run against Iceberg in
tests/spark/storage/test_lake_maintenance.py.
"""

from eonje.storage.lake.maintenance import OrphanKinds, orphan_kinds

# Table folders as the Iceberg JDBC catalog lays them out: <warehouse>/<namespace>/<table>
OBS_STATUS_DIR = "s3://eonje-warehouse/stg/obs_status"
UNPARTITIONED_DIR = "s3://eonje-warehouse/stg/t"


def test_a_file_in_the_metadata_folder_counts_as_metadata() -> None:
    # GIVEN an old metadata.json directly under the table's metadata folder
    paths = (f"{OBS_STATUS_DIR}/metadata/00012-x.metadata.json",)

    # WHEN the paths are counted by kind
    kinds = orphan_kinds(paths)

    # THEN it counts as metadata only
    assert kinds == OrphanKinds(metadata=1, data=0, other=0)


def test_a_file_in_a_partition_folder_under_data_counts_as_data() -> None:
    # GIVEN a Parquet file inside a date partition folder under the table's data folder
    paths = (f"{OBS_STATUS_DIR}/data/observed_date=2026-12-01/x.parquet",)

    # WHEN the paths are counted by kind
    kinds = orphan_kinds(paths)

    # THEN it counts as data only
    assert kinds == OrphanKinds(metadata=0, data=1, other=0)


def test_a_file_directly_under_data_without_a_partition_folder_counts_as_data() -> None:
    # GIVEN a Parquet file of an unpartitioned table, directly under its data folder
    paths = (f"{UNPARTITIONED_DIR}/data/x.parquet",)

    # WHEN the paths are counted by kind
    kinds = orphan_kinds(paths)

    # THEN it counts as data only
    assert kinds == OrphanKinds(metadata=0, data=1, other=0)


def test_a_file_directly_under_the_table_folder_counts_as_other() -> None:
    # GIVEN a Parquet file outside both data/ and metadata/, directly in the table folder
    paths = (f"{OBS_STATUS_DIR}/x.parquet",)

    # WHEN the paths are counted by kind
    kinds = orphan_kinds(paths)

    # THEN it counts as other, whatever its file extension
    assert kinds == OrphanKinds(metadata=0, data=0, other=1)


def test_no_paths_count_as_zero_of_every_kind() -> None:
    # GIVEN no orphan files at all
    paths: tuple[str, ...] = ()

    # WHEN the paths are counted by kind
    kinds = orphan_kinds(paths)

    # THEN every kind is zero
    assert kinds == OrphanKinds(metadata=0, data=0, other=0)


def test_mixed_paths_are_counted_per_kind_and_add_up_to_the_number_of_paths() -> None:
    # GIVEN 3 metadata files, 2 data files (with and without a partition folder) and 1 other file,
    # interleaved across two tables
    paths = (
        f"{OBS_STATUS_DIR}/metadata/00012-x.metadata.json",
        f"{OBS_STATUS_DIR}/data/observed_date=2026-12-01/x.parquet",
        f"{OBS_STATUS_DIR}/metadata/snap-123-1-x.avro",
        f"{OBS_STATUS_DIR}/x.parquet",
        f"{UNPARTITIONED_DIR}/data/x.parquet",
        f"{UNPARTITIONED_DIR}/metadata/00003-x.metadata.json",
    )

    # WHEN the paths are counted by kind
    kinds = orphan_kinds(paths)

    # THEN each kind has its own count, and the three counts add up to every path given
    assert kinds == OrphanKinds(metadata=3, data=2, other=1)
    assert kinds.metadata + kinds.data + kinds.other == len(paths)
