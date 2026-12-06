-- The actual unit price is the weighted average over the period and not the mean of
-- the line prices. A supplier who raises the price on a small line and holds it on a
-- large one has barely moved the cost, and an unweighted mean says otherwise.
select
    item_code,
    count(*) as invoice_lines,
    sum(quantity) as purchased_quantity,
    sum(extended_cost) as purchase_cost,
    sum(extended_cost) / nullif(sum(quantity), 0) as actual_unit_price
from {{ ref('stg_supplier_invoices') }}
group by 1
