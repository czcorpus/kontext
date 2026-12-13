-- mysql_corparch: a search backend instance serving a corpus
-- (an ID of an item from <search_backends><backends> in the main configuration;
-- NULL = the default backend)
ALTER TABLE kontext_corpus ADD COLUMN search_backend varchar(63) DEFAULT NULL;
