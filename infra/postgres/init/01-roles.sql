-- Dev-only roles matching .env.example. Table grants (INSERT-only on append-only tables, etc.)
-- are applied by the B03 migration, not here.
CREATE ROLE drop_migrator LOGIN PASSWORD 'drop';
CREATE ROLE drop_app LOGIN PASSWORD 'drop';
CREATE ROLE drop_readonly LOGIN PASSWORD 'drop';

ALTER DATABASE drop OWNER TO drop_migrator;
GRANT CONNECT ON DATABASE drop TO drop_app, drop_readonly;
ALTER SCHEMA public OWNER TO drop_migrator;
GRANT USAGE ON SCHEMA public TO drop_app, drop_readonly;
