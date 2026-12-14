ALTER TABLE registration_account
    ALTER COLUMN legal_first_name DROP NOT NULL,
    ALTER COLUMN legal_last_name DROP NOT NULL,
    ALTER COLUMN phone_e164 DROP NOT NULL,
    ALTER COLUMN gender DROP NOT NULL;
