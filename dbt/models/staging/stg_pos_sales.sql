-- One row per store per day per menu item. The cast is here rather than in the mart
-- because sold_at arrives as a string from two of the three transports.
select
    store_id,
    cast(sold_at as timestamp) as sold_at,
    cast(sold_at as date) as sold_on,
    menu_item_id,
    cast(quantity_sold as integer) as quantity_sold,
    cast(net_sales as decimal(12, 2)) as net_sales
from {{ source('raw', 'pos_sales') }}
