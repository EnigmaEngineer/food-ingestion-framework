-- Invoice lines with no store, because the distributor bills the group. Anything
-- downstream of this is at item grain and the README says so.
select
    invoice_no,
    cast(invoice_line as integer) as invoice_line,
    cast(invoiced_at as timestamp) as invoiced_at,
    supplier_id,
    item_code,
    cast(quantity as decimal(14, 4)) as quantity,
    quantity_unit,
    cast(unit_price as decimal(14, 4)) as unit_price,
    cast(extended_cost as decimal(14, 2)) as extended_cost
from {{ source('raw', 'supplier_invoices') }}
