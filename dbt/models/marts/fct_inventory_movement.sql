-- Opening and closing per item across all stores. A single count date gives opening
-- equal to closing, so usage collapses to the purchase total, and single_count carries
-- that forward rather than leaving it to be inferred from a zero.
with bounds as (
    select
        item_code,
        min(counted_at) as first_counted_at,
        max(counted_at) as last_counted_at,
        count(distinct counted_at) as count_dates
    from {{ ref('stg_inventory_counts') }}
    group by 1
),
opening as (
    select c.item_code, sum(c.counted_quantity) as opening_inventory
    from {{ ref('stg_inventory_counts') }} as c
    join bounds as b
        on b.item_code = c.item_code and b.first_counted_at = c.counted_at
    group by 1
),
closing as (
    select c.item_code, sum(c.counted_quantity) as closing_inventory
    from {{ ref('stg_inventory_counts') }} as c
    join bounds as b
        on b.item_code = c.item_code and b.last_counted_at = c.counted_at
    group by 1
)
select
    b.item_code,
    o.opening_inventory,
    cl.closing_inventory,
    b.count_dates,
    b.count_dates = 1 as single_count
from bounds as b
join opening as o on o.item_code = b.item_code
join closing as cl on cl.item_code = b.item_code
