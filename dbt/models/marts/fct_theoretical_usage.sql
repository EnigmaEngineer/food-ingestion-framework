-- What the recipes say the sales consumed. A menu item with no recipe line would
-- disappear here, which is why the join is inner and a separate test counts the menu
-- items in sales that the seed does not cover.
with sold as (
    select menu_item_id, sum(quantity_sold) as servings
    from {{ ref('stg_pos_sales') }}
    group by 1
)
select
    r.item_code,
    sum(s.servings * r.quantity_per_serving) as theoretical_quantity
from sold as s
join {{ ref('recipe_lines') }} as r
    on r.menu_item_id = s.menu_item_id
group by 1
