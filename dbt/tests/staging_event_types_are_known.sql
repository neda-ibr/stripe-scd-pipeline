-- Every staged event must have a known type_rank (rows returned = failures).
select event_id, event_type
from {{ ref('stg_stripe__events') }}
where type_rank is null
