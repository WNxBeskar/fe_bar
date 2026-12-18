"""Grant USE CATALOG to the apps' service principals. The catalog already exists outside the bundle, so this is a
job task; schema-level grants are declared on the bundle's schemas in databricks.yml."""

import argparse

from pyspark.sql import SparkSession


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--catalog", default="fe_bar_tinsley_catalog")
    p.add_argument("--principals", nargs="+", required=True, help="service principal application ids")
    a = p.parse_args()
    spark = SparkSession.builder.getOrCreate()
    for sp in a.principals:
        spark.sql(f"GRANT USE CATALOG ON CATALOG {a.catalog} TO `{sp}`")
        print(f"GRANT USE CATALOG ON CATALOG {a.catalog} TO {sp}")
    spark.sql(f"SHOW GRANTS ON CATALOG {a.catalog}").show(truncate=False)


if __name__ == "__main__":
    main()
