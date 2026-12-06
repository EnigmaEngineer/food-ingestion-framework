select
    store_id,
    cast(counted_at as timestamp) as counted_at,
    item_code,
    cast(counted_quantity as decimal(14, 4)) as counted_quantity,
    quantity_unit
from {{ source('raw', 'inventory_counts') }}
