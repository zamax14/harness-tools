# geopandas basics

Verified on geopandas 1.2.0, shapely 2.2, pyogrio (the default I/O engine) and pyproj. The
snippets were executed. geopandas 1.x requires shapely 2 and removed PyGEOS, `geopandas.datasets`
and the `sjoin(op=...)` keyword.

## CRS: the rule that prevents most geo bugs

A CRS (coordinate reference system) says what the numbers mean. EPSG:4326 means longitude and
latitude in degrees. Projected CRSs (UTM zones, national LCC projections) are in meters.

| Operation | CRS to use |
|---|---|
| Storage, interchange, web maps | EPSG:4326 (lon/lat) |
| Distance, buffer, area, length, nearest | A projected CRS in meters: `gdf.estimate_utm_crs()`, or a national one (Mexico: EPSG:6372 "Mexico ITRF2008 / LCC") |
| Web tiles / basemaps | EPSG:3857 (display only; areas badly distorted) |
| Joins and overlays | Both inputs in the same CRS (any) |

```python
import geopandas as gpd

pts = gpd.read_file("stores.gpkg")
pts.crs                                   # always check; None means unknown
utm = pts.estimate_utm_crs()              # best UTM zone for the data's extent
pts_m = pts.to_crs(utm)                   # reproject: transforms coordinates
pts_m["buffer_1km"] = pts_m.buffer(1_000) # meters, correct
```

| Method | Does | Use when |
|---|---|---|
| `to_crs(crs)` | Transforms coordinates into another CRS | Changing projection |
| `set_crs(crs)` | Labels data whose CRS is missing; coordinates unchanged | Source file lacked CRS metadata and you know the true CRS |
| `set_crs(crs, allow_override=True)` | Relabels, overwriting | Almost never; usually a bug |

```python
# Bad: buffer of 0.01 "degrees", which is a different size at every latitude and not a circle in meters
pts.to_crs(4326).buffer(0.01)
# Bad: area in square degrees
zones.area
# Good
zones.to_crs(zones.estimate_utm_crs()).area / 1e6     # km²
```

geopandas warns when you compute area or distance in a geographic CRS. Treat that warning as an
error.

Data that spans several UTM zones (a whole country, or global data) needs an equal-area CRS for
areas (national LCC/Albers, or EPSG:6933 global), or geodesic computations with
`pyproj.Geod`.

## Reading and writing

```python
gdf = gpd.read_file("parcels.gpkg", layer="parcels",
                    columns=["clave", "uso"],                 # read only needed attributes
                    where="uso = 'habitacional'",             # SQL filter pushed into GDAL
                    bbox=(-103.5, 20.5, -103.2, 20.8),        # spatial filter in the layer's CRS
                    use_arrow=True)                           # faster read via Arrow
gpd.list_layers("parcels.gpkg")                               # layers in a multi-layer file

gdf.to_parquet("parcels.parquet", write_covering_bbox=True)   # GeoParquet with bbox column
gpd.read_parquet("parcels.parquet", bbox=(-103.5, 20.5, -103.2, 20.8), columns=["clave", "geometry"])
gdf.to_file("parcels.gpkg", layer="parcels")                  # for QGIS/GIS users
```

| Format | Use |
|---|---|
| GeoParquet | Pipelines and storage. Fast, typed, columnar. `write_covering_bbox=True` enables bbox-filtered reads |
| GeoPackage (`.gpkg`) | Exchange with GIS users. One file, many layers |
| Shapefile | Only when forced. 10-char column names, 2 GB limit, sidecar files |
| GeoJSON | Small web payloads. Always EPSG:4326 |
| FlatGeobuf | Streaming or HTTP range reads of large vector data |

## Spatial joins

```python
# Which zone is each store in?
stores_z = gpd.sjoin(stores, zones[["zone_id", "geometry"]], how="left", predicate="within")
```

- `predicate`: `intersects` (default), `within`, `contains`, `covers`, `covered_by`, `touches`,
  `crosses`, `overlaps`, `dwithin` (with `distance=` in CRS units).
- Both frames must share a CRS. geopandas raises on a mismatch, so reproject one side first.
- Duplicates: a point on a shared border, or in overlapping zones, matches several polygons and
  appears several times. Decide a rule (`drop_duplicates("store_id")`, or prefer `within` plus
  tie-breaking) and assert the row count.
- The right frame's index lands in an `index_right` column (in 1.x the right index name is kept if
  it has one). Select only the columns you need from the right side to avoid suffix clutter.

```python
assert stores_z["store_id"].is_unique, "store matched multiple zones"
```

### Nearest and within-distance

```python
crs_m = stores.estimate_utm_crs()
nearest = gpd.sjoin_nearest(
    stores.to_crs(crs_m), hospitals.to_crs(crs_m)[["hospital_id", "geometry"]],
    how="left", max_distance=20_000, distance_col="dist_m",      # meters, bounded search = fast
)
near_1km = gpd.sjoin(stores.to_crs(crs_m), hospitals.to_crs(crs_m), predicate="dwithin", distance=1_000)
```

Always use a projected CRS for `sjoin_nearest`, because geographic distances are meaningless.
Set `max_distance` to bound the search.

## Overlay, dissolve, clip

```python
inter = gpd.overlay(parcels, flood_zones, how="intersection")   # new geometries = pieces of both
inter["area_m2"] = inter.to_crs(crs_m).area

by_region = zones.dissolve(by="region", aggfunc={"population": "sum"})   # merge polygons per group
city_pts = gpd.clip(points, city_boundary)                             # keep only inside boundary
outline = zones.union_all()                                            # single geometry (unary_union is deprecated)
```

- `overlay` computes new geometries and is expensive. If you only need "which polygon", use
  `sjoin`.
- To apportion attributes such as population by area overlap, compute areas in an equal-area or
  projected CRS after the overlay.

## Geometry validity

```python
bad = ~gdf.is_valid
gdf.loc[bad, "geometry"] = gdf.loc[bad, "geometry"].make_valid()
gdf = gdf[~gdf.is_empty & gdf.geometry.notna()]
```

Invalid polygons (self-intersections, bow-ties) make overlays and unions raise or return wrong
results. Validate on ingest. `make_valid()` can change the geometry type, for example a polygon
can become a MultiPolygon or a GeometryCollection, so check `geom_type` afterwards.

## Performance

- The spatial index is built automatically for `sjoin`/`clip`. For custom queries use
  `gdf.sindex.query(geoms, predicate="intersects")`, which returns index pairs and is vectorized.
- Shapely 2 operations are vectorized over arrays. Never loop
  `for geom in gdf.geometry: geom.buffer(...)`. Call `gdf.buffer(...)`.
- Simplify heavy polygons for display or coarse analysis: `gdf.simplify(10)` in meters in a
  projected CRS, or `simplify_coverage` to keep shared borders consistent.
- Filter early with `bbox`/`where`/`columns` on read.
- For tens of millions of features or large joins, use the DuckDB `spatial` extension
  (`ST_Read`, `ST_Intersects` with an R-tree index), or dask-geopandas. Bring the result back
  with `gpd.GeoDataFrame.from_arrow(...)` or `ST_AsWKB` plus `gpd.GeoSeries.from_wkb`.

## Common Mexican-data notes

- INEGI Marco Geoestadístico layers typically ship in Lambert Conformal Conic on ITRF2008 (EPSG:6372).
  Check `.crs` before joining with GPS points in EPSG:4326.
- CVEGEO keys (state 2 digits, municipality 3, AGEB) must be read as strings to keep leading
  zeros. Pass `dtype` overrides, or cast after reading.

## Pitfalls

- Distances or areas in EPSG:4326.
- Using `set_crs` when you meant `to_crs`, which mislabels the data and puts points in the ocean.
- Lon/lat order. Shapely and GeoJSON use (x=lon, y=lat), so `points_from_xy(lon, lat)`, never
  `(lat, lon)`.
- Spatial join row explosion from overlapping polygons, unchecked.
- Shapefile column names silently truncated to 10 characters.
- Old APIs: `sjoin(op=)` (use `predicate=`), `unary_union` (use `union_all()`),
  `geopandas.datasets` (use the `geodatasets` package), and `buffer(resolution=)` (use
  `quad_segs=` in 1.2).

Sources:
- https://geopandas.org/en/stable/docs/user_guide/projections.html
- https://geopandas.org/en/stable/docs/user_guide/mergingdata.html
- https://geopandas.org/en/stable/docs/user_guide/io.html
- https://geopandas.org/en/stable/docs/changelog.html
- https://geopandas.org/en/stable/docs/reference/api/geopandas.sjoin_nearest.html
- https://duckdb.org/docs/stable/core_extensions/spatial/overview
- https://epsg.io/6372
