{% materialization semantic_graph, adapter='bigquery' %}
  {%- set target_relation = this -%}
  {%- set build_sql -%}
    CREATE OR REPLACE PROPERTY GRAPH {{ target_relation }}
    {{ sql }}
  {%- endset -%}

  {{ run_hooks(pre_hooks) }}
  {% call statement('main') -%}
    {{ build_sql }}
  {%- endcall %}
  {{ run_hooks(post_hooks) }}

  {{ return({'relations': []}) }} {# Avoid caching Property Graph as a table/view #}
{% endmaterialization %}
