\set ON_ERROR_STOP on
\getenv agent_pw AGENT_DB_PASSWORD
\getenv gateway_pw LITELLM_DB_PASSWORD
CREATE ROLE agent_state LOGIN PASSWORD :'agent_pw';
CREATE DATABASE agent OWNER agent_state;
CREATE ROLE litellm LOGIN PASSWORD :'gateway_pw';
CREATE DATABASE litellm OWNER litellm;
