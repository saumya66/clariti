# Clariti Operator Notes

## Assign hosted AI credit to a user

Run these commands from the repository root. The user must register first, and the
email must match the account in the production `users` collection.

Set a user's total AI-credit allowance to a specific dollar amount:

```bash
cloud-backend/.venv/bin/python \
  cloud-backend/scripts/set_user_ai_credit.py \
  user@example.com 5.00
```

Add credit to the user's existing allowance without replacing it:

```bash
cloud-backend/.venv/bin/python \
  cloud-backend/scripts/set_user_ai_credit.py \
  user@example.com 2.00 --add
```

Credit is stored in the MongoDB `users` collection as:

- `free_credit_microusd`: the user's total allowance
- `spent_microusd`: the user's cumulative charged usage

The remaining balance is calculated rather than stored:

```text
remaining_microusd = max(free_credit_microusd - spent_microusd, 0)
```

One dollar equals `1_000_000` microdollars. Do not reset `spent_microusd` when
adding credit. After changing an allowance, reopen the Settings page in Clariti
to fetch and display the updated balance.

The script reads the cloud-backend environment configuration, so confirm it is
pointing at the intended MongoDB database before changing a user's allowance.
