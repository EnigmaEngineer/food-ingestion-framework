-- The usage half on its own. A negative excess is not money saved. It means the count
-- says less was consumed than the recipes consumed, which is a counting error or a
-- recipe overstating its portion, and below_theoretical carries that rather than
-- letting a reader read a credit into the sign.
select
    item_code,
    actual_usage - theoretical_quantity as excess_quantity,
    usage_variance as excess_cost,
    case
        when theoretical_quantity = 0 then null
        else (actual_usage - theoretical_quantity) / theoretical_quantity
    end as excess_share,
    actual_usage < theoretical_quantity as below_theoretical
from {{ ref('fct_food_cost_variance') }}
