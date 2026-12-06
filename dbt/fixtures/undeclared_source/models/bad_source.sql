-- The planted defect. supplier_invoces is a typo and sources.yml declares no table of
-- that name, so parse has to refuse it. This is the dbt equivalent of the misspelled
-- Terraform attribute under infra/fixtures.
select item_code
from {{ source('raw', 'supplier_invoces') }}
