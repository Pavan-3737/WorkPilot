CREATE TABLE active_schedule_version (
    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
    version TEXT CHECK (
        version IS NULL OR (
            length(version) = 64 AND
            version NOT GLOB '*[^a-f0-9]*'
        )
    )
);

INSERT INTO active_schedule_version (singleton_id, version) VALUES (1, NULL);
