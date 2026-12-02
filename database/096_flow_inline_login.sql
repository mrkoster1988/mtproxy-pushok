-- The request owns its code and attempt budget. Grant cleanup removes both.
CREATE TABLE IF NOT EXISTS flow_login_codes (
    request_id UUID PRIMARY KEY REFERENCES flow_device_requests(id) ON DELETE CASCADE,
    user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    code_mac CHAR(64) NOT NULL,
    attempts SMALLINT NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5)
);
-- One delivery slot per cabinet user, including across simultaneous devices.
CREATE TABLE IF NOT EXISTS flow_login_delivery (
    user_id UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    sent_at TIMESTAMPTZ NOT NULL
);
