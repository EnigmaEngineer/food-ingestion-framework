{# A generic test that a set of columns is unique together.
   The group by has to list the columns rather than count distinct over a
   concatenation, because concatenating ab with c and a with bc gives the same string
   and the test would pass on a genuine duplicate. #}
{% test unique_combination(model, columns) %}
select {{ columns | join(', ') }}
from {{ model }}
group by {{ columns | join(', ') }}
having count(*) > 1
{% endtest %}
