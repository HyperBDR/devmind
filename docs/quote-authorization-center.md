# Quotation authorization center (#492)

## Scope

- Member roles, explicitly configured quotation/invoice visibility and credit-note
  access are managed in the Member permissions tab.
- The Approval rules tab maintains the built-in all-approval and explicit
  exemption rules plus reusable amount/discount rules. One reviewed request
  saves a rule and its selected members atomically.
- Existing file/folder access requests, grants and expiry management remain
  available under the existing file and access grants disclosure.
- Existing users retain their original access unless a scope or role is
  explicitly changed. A null scope means existing main-branch access behavior,
  not an automatic widening or restriction.
- Historical approval data is not part of this independent change.

## Independent decision contract

`quotation.services.authorization.evaluate_quote_authorization(actor, quote, items)`
returns `requires_approval`, `reasons`, the effective authorization snapshot and
revision. It locks the configuration while evaluating; no remote request,
approval instance, template, Feishu credential or scheduler is involved.
A consumer can persist this exact result alongside its immutable quote version.
The simpler `decision` function returns the same reasons for existing callers.

The separate approval workflow integration consumes this contract. This change
does not add an external approval flow or alter the existing quotation
generation state machine. The configuration screen explicitly notes this
boundary: rules can be configured and evaluated independently, but automatic
submission for approval requires the separate workflow integration. Do not
claim the standalone deployment sends approvals.

## Migration and compatibility

The independent migrations create only authorization/scope configuration and
add the viewer role choices. The singleton configuration is initialized without
changing any user, invoice, document or existing quotation. Existing roles,
legacy access grants and grant expiration times remain intact; authorization
assignments never widen module access. An explicitly removed rule member falls
back to the safe all-approval rule rather than a more permissive inherited rule.

The already-applied migrations in the original combined local development
environment are not rewritten. Any future integration branch must rebase its
own approval-record migration on the actual migration graph.
