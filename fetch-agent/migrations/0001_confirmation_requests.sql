CREATE TABLE confirmation_requests (
    sender_key TEXT NOT NULL,
    sender_key_version INTEGER NOT NULL,
    request_ref TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN (
            'awaiting_customer_decision',
            'awaiting_time_selection',
            'pending_business_confirmation',
            'cancelled'
        )
    ),
    state_json TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version >= 1),
    created_at_us INTEGER NOT NULL,
    updated_at_us INTEGER NOT NULL,
    expires_at_us INTEGER NOT NULL,
    PRIMARY KEY (sender_key, request_ref)
);

CREATE INDEX idx_confirmation_requests_expires_at
    ON confirmation_requests (expires_at_us);
