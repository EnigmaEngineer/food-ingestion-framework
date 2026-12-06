-- Items whose price gap is too wide to be a price.
--
-- This check exists because of the egg basis and it is honest about what it is. It
-- cannot tell a basis error from two different products, and on the committed data
-- every row it returns is the second kind. White potatoes against russet and field
-- tomatoes against roma are a retail average standing in for a wholesale cost, which
-- is a comparison problem and not a unit problem.
--
-- The threshold is a judgement and not a measured bound. It is wide enough that no
-- month in these series moves this far and narrow enough to catch a twelvefold basis
-- error. Both facts are in the README beside the number.
select
    item_code,
    price_gap_share,
    reference_basis_converted,
    abs(price_gap_share) as gap_magnitude
from {{ ref('fct_food_cost_variance') }}
where abs(price_gap_share) > {{ var('basis_suspect_share') }}
