-- The newest month per item, chosen by year and month rather than by the service's
-- own latest flag. A capture assembled from two calls can carry two rows flagged
-- latest, and this project's capture is refreshed by a script that can be run twice.
with ranked as (
    select
        item_code,
        price_year,
        price_month,
        price_per_invoice_unit,
        basis_converted,
        row_number() over (
            partition by item_code
            order by price_year desc, price_month desc
        ) as recency
    from {{ ref('stg_market_prices') }}
)
select
    item_code,
    price_year,
    price_month,
    price_per_invoice_unit as reference_unit_price,
    basis_converted as reference_basis_converted
from ranked
where recency = 1
