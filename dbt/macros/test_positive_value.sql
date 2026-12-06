{# A generic test that a column is strictly above zero.
   dbt_utils.accepted_range is the usual way to write this and dbt deps cannot reach
   the package registry from the machine this project is built on, so the two tests
   this project actually needed are written here instead. Four lines of SQL against a
   package that will not install is the right trade, and it keeps dbt parse meaningful
   rather than failing on a missing macro. #}
{% test positive_value(model, column_name) %}
select *
from {{ model }}
where {{ column_name }} is null or {{ column_name }} <= 0
{% endtest %}
