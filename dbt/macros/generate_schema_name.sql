{# Without this override a profile schema of analytics and a model schema of marts
   resolve to analytics_marts, which is dbt appending rather than replacing. The
   staging and marts names in dbt_project.yml are the schemas the Snowflake
   configuration in infra/snowflake.tf actually creates, so the appended form resolves
   into a schema nothing declares and the failure arrives at run time rather than at
   parse time. A custom schema is used as written and the profile schema is the
   fallback for a model that declares none. #}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
