-- The day's model. Theoretical against actual, split into a usage half and a price
-- half, with the part neither half explains kept as a column instead of dropped.
--
-- usage_variance and price_variance add up to total_variance only when the standard
-- cost and the market reference are the same number. They are not. The standard cost
-- is what the item contract declares and the reference is what BLS published last
-- month, so the residual is the standard cost drifting away from the market. That is a
-- third thing with an owner of its own, which is purchasing rather than the kitchen,
-- and hiding it inside one of the other two halves is how it stays invisible.
with usage as (
    select
        p.item_code,
        p.purchased_quantity,
        p.purchase_cost,
        p.actual_unit_price,
        p.invoice_lines,
        m.opening_inventory,
        m.closing_inventory,
        m.single_count,
        p.purchased_quantity + m.opening_inventory - m.closing_inventory as actual_usage
    from {{ ref('fct_purchases') }} as p
    join {{ ref('fct_inventory_movement') }} as m
        on m.item_code = p.item_code
)
select
    u.item_code,
    t.theoretical_quantity,
    u.purchased_quantity,
    u.opening_inventory,
    u.closing_inventory,
    u.actual_usage,
    -- The money actually spent on purchases, as opposed to actual_cost below, which is
    -- usage at the actual price. The two are different questions and the price variance
    -- is a share of this one. It sat in the CTE and never reached the select list until
    -- the report asked for a denominator.
    u.purchase_cost,
    u.invoice_lines,
    u.single_count as single_inventory_count,
    c.standard_unit_cost,
    u.actual_unit_price,
    r.reference_unit_price,
    r.price_year,
    r.price_month,
    r.reference_basis_converted,
    t.theoretical_quantity * c.standard_unit_cost as theoretical_cost,
    u.actual_usage * u.actual_unit_price as actual_cost,
    (u.actual_usage - t.theoretical_quantity) * c.standard_unit_cost as usage_variance,
    (u.actual_unit_price - r.reference_unit_price) * u.purchased_quantity
        as price_variance,
    (u.actual_usage * u.actual_unit_price)
        - (t.theoretical_quantity * c.standard_unit_cost) as total_variance,
    (u.actual_unit_price - r.reference_unit_price) / r.reference_unit_price
        as price_gap_share
from usage as u
join {{ ref('fct_theoretical_usage') }} as t on t.item_code = u.item_code
join {{ ref('item_standard_costs') }} as c on c.item_code = u.item_code
join {{ ref('fct_latest_market_price') }} as r on r.item_code = u.item_code
