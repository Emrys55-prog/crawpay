-- Seeds the fixed permission list and the platform "Super Admin" role.
-- Safe to run more than once (INSERT IGNORE on unique names).
--
-- Deliberately NOT seeded:
--   * Any user or password. Create the first Super Admin with a script that
--     hashes a password you choose; never put credentials in a seed file.
--   * "Client Admin": this is created per organization (with the permissions
--     below that have scope 'organization') when an organization is created.

INSERT IGNORE INTO permissions (name, description, scope) VALUES
    ('organizations.view',       'View organizations',                    'platform'),
    ('organizations.create',     'Register organizations',                'platform'),
    ('organizations.update',     'Update organization details',           'platform'),
    ('organizations.suspend',    'Suspend or reactivate organizations',   'platform'),
    ('organizations.confirm_deletion', 'Confirm or reject organization deletion', 'platform'),
    ('platform.users.manage',      'Manage platform users',                 'platform'),
    ('platform.audit_logs.view',   'View platform audit logs',              'platform'),

    ('organization.view',        'View the organization profile',         'organization'),
    ('organization.update',      'Update organization contacts',          'organization'),
    ('organization.delete',      'Delete or restore the organization',    'organization'),

    ('clients.view',             'View merchant clients',                 'organization'),
    ('clients.create',           'Register merchant clients',             'organization'),
    ('clients.update',           'Update merchant clients',               'organization'),
    ('clients.revoke_credentials','Rotate or revoke client API credentials','organization'),

    ('transactions.view',        'View the transaction list',             'organization'),
    ('transactions.view_details','View transaction details',              'organization'),
    ('transactions.export',      'Export transactions',                   'organization'),

    ('users.view',               'View users',                            'organization'),
    ('users.create',             'Create users',                          'organization'),
    ('users.update',             'Update users',                          'organization'),
    ('users.disable',            'Disable users',                         'organization'),

    ('roles.view',               'View roles',                            'organization'),
    ('roles.create',             'Create roles',                          'organization'),
    ('roles.update',             'Update roles',                          'organization'),
    ('roles.delete',             'Delete roles',                          'organization'),
    ('roles.assign',             'Assign roles to users',                 'organization'),

    ('payments.view',            'View payment settings',                 'organization'),
    ('payments.initiate',        'Initiate payments from the dashboard',  'organization'),
    ('payments.configure',       'Configure M-Pesa credentials',          'organization'),

    ('audit_logs.view',          'View audit logs',                       'organization');

INSERT IGNORE INTO roles (organization_id, name, description, is_system)
VALUES (NULL, 'Super Admin', 'Platform administrator', 1);

-- Super Admin receives platform permissions only, never organization data permissions.
INSERT IGNORE INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id
  FROM roles r
 CROSS JOIN permissions p
 WHERE r.organization_id IS NULL AND r.name = 'Super Admin' AND p.scope = 'platform';