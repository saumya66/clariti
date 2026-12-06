# SauceDemo pilot observations

This log captures what Clariti does on its first attempt during a simulated
company pilot. Preserve the original result before refining inputs or making
product changes. Observations are hypotheses until checked against the app and
the run evidence.

## Original pilot inputs

The following inputs were proposed for the pilot. The user shared the resulting
summary and test cases; the exact contents actually entered have not yet been
independently verified. Confirm them before using this as a regression fixture.

**Project name:** SauceDemo Commerce Pilot

**Project description:** A demo e-commerce web application used to test authentication, product browsing, cart management, and checkout.

**Proposed project text context:**

```text
SauceDemo is a demo e-commerce store at https://www.saucedemo.com/.

A customer signs in and reaches a Products inventory page. Products have a name, description, price, and an Add to cart button. Added products appear in the shopping cart. From the cart, the customer can continue to checkout, provide customer information, review the order, and finish it.

Public test accounts:
- standard_user / secret_sauce is a valid customer.
- locked_out_user / secret_sauce is a locked customer and must not be allowed to sign in.

This is a demonstration store. Completing an order does not create a real purchase.
```

**Proposed project memory:**

```text
- Begin tests from the SauceDemo login page unless the test explicitly requires another state.
- Use only visible user-interface controls.
- Do not navigate directly to internal page URLs.
- Verify important outcomes visually rather than assuming an action succeeded.
- The standard user must be able to sign in.
- The locked-out user must see an error and remain signed out.
- Cart contents and checkout totals must correspond to the products selected.
- Completing checkout is safe because this is a demonstration store.
```

**Suite name:** Authentication and Checkout Release

**Proposed suite description:** Validate the critical customer journey from login through completed checkout, including important authentication and checkout failure cases.

**Proposed suite text note:**

```text
Release scope:

1. A valid customer can sign in and see the product inventory.
2. A locked customer cannot sign in and sees a meaningful error.
3. A signed-in customer can add the Sauce Labs Backpack to the cart.
4. The cart must contain the selected product with the expected name and price.
5. Checkout requires first name, last name, and postal code.
6. A customer with valid checkout information can review and complete the order.
7. After completion, the customer sees confirmation that the order was successful.

Use Jane Doe and postal code 560001 as safe checkout data.
```

## Original output

**What AI understood:**

> SauceDemo is an e-commerce demo application that enables customers to browse product inventory, manage shopping carts, and complete orders. Valid customers can sign in to view products with details (name, description, price) and add items like the Sauce Labs Backpack to their cart. The checkout flow requires customer information (first name, last name, postal code) before order review and completion, with locked accounts prevented from accessing the system. After successful order submission, customers receive confirmation; this is a demonstration store where transactions are not real.

The following are the test names, descriptions, and expected results shared by
the user. Full saved steps and execution results have not yet been captured.

| ID | Type / priority | Test and description | Expected result |
| --- | --- | --- | --- |
| TC-001 | functional / critical | **Verify standard user can successfully login.** Confirm that a valid standard user can authenticate and access the inventory page. | User is authenticated, redirected to inventory page, and product list is displayed. |
| TC-002 | functional / critical | **Verify locked-out user cannot login.** Confirm that locked accounts are prevented from accessing the system. | Login fails with error message 'Sorry, this user has been locked out' and user remains on login page. |
| TC-003 | negative / high | **Verify login fails with invalid credentials.** Confirm that incorrect username/password combination is rejected. | Login fails with error message and user remains on login page. |
| TC-004 | UI / high | **Verify product inventory displays correctly.** Confirm that all products are displayed with correct details after login. | All products are visible with complete information including Sauce Labs Backpack and other items. |
| TC-005 | functional / critical | **Verify user can add product to cart.** Confirm that authenticated users can add items to their shopping cart. | Product is added to cart, cart icon shows updated count, and success feedback is provided. |
| TC-006 | UI / high | **Verify cart displays added items correctly.** Confirm that the shopping cart shows all added products with correct details. | Cart page displays all added items with accurate product information and pricing. |
| TC-007 | negative / high | **Verify checkout requires customer information.** Confirm that checkout flow enforces required fields (first name, last name, postal code). | Checkout fails with error message indicating required fields are missing. |
| TC-008 | functional / critical | **Verify user can complete checkout with valid information.** Confirm that users can successfully complete the entire checkout flow. | Order is submitted successfully and user receives order confirmation page. |
| TC-009 | UI / high | **Verify order confirmation displays after successful checkout.** Confirm that users receive proper confirmation after order completion. | Confirmation page displays success message and order summary information. |
| TC-010 | edge case / medium | **Verify checkout with empty postal code fails validation.** Confirm that postal code field is validated as required. | Checkout fails with validation error for postal code field. |

**Original coverage notes:**

> Test cases cover critical authentication flows (valid/invalid/locked users), product inventory display, cart management, multi-step checkout validation, and order confirmation. Additional edge cases could include: testing with special characters in customer information, very long postal codes, multiple product additions, cart item removal, and logout functionality. Accessibility testing for login form labels and error messages is recommended but not included in this set.

## Context and test generation

**Scenario:** A company asks Clariti to validate authentication, cart, and
checkout for a release using SauceDemo. The provided requirements include valid
and locked users, a named product, cart name and price, required checkout fields,
and successful order confirmation.

**What worked:** The context summary captured the main commerce journey, locked
accounts, required customer information, and order confirmation. The first
generated suite covered valid, locked, and invalid login; inventory; cart;
checkout validation; and successful checkout.

**Observations to investigate:**

- The summary omitted explicit checks for the selected product's name and price
  in the cart, and for blocking checkout when required fields are missing. The
  generated suite did include broad checks for these, so omission from the
  summary alone is not proof of a generation failure.
- TC-004 asks for all products and correct details without providing a reference
  for what all products or correct details are.
- TC-005 expects separate success feedback, although the brief did not specify
  it. Check the actual site before calling this a false requirement.
- TC-006 asks for accurate cart pricing without stating a comparison source.
- TC-007 groups three required fields into one case; TC-010 separately tests a
  missing postal code. Check whether the suite actually validates each field.
- TC-009 expects order summary information on the confirmation page, which was
  not specified in the brief. Verify the page before treating it as incorrect.
- TC-008 and TC-009 overlap around order confirmation.
- The displayed descriptions do not make the starting state and setup for each
  case explicit. Inspect the saved test steps and observe execution before
  concluding that this information is missing from the executable tests.

**Next:** Run the original suite or an initial subset, recording the actual
behavior, verdict, and evidence. Do not regenerate solely to improve the first
response. Later investigate the appropriate prompts, context, or product changes
once recurring issues and their causes are clear.

## Regenerated suite after review feedback

The user requested clearer setup and outcomes, specified accounts and checkout
data, individual required-field checks, a cart name/price comparison, removal of
unsubstantiated expectations, and less redundancy. The exact feedback was
recommended in the chat; confirm what was entered before using it as a fixture.

The user reported these regenerated case descriptions and expected results:

| ID | Type / priority | Case and description | Expected result |
| --- | --- | --- | --- |
| TC-001 | functional / critical | **Verify standard user can successfully log in.** Confirm that a standard user can authenticate with valid credentials and access the inventory page. | User is authenticated and inventory page loads displaying available products. |
| TC-002 | negative / critical | **Verify locked-out user cannot log in.** Confirm that a locked-out user is prevented from accessing the system with appropriate error messaging. | Login fails with error message indicating user is locked out; user remains on login page. |
| TC-003 | functional / critical | **Verify user can add product to cart from inventory.** Confirm that a logged-in user can add an in-stock product to their shopping cart. | Sauce Labs Backpack is added to cart and cart count increments by 1. |
| TC-004 | functional / high | **Verify cart displays correct product details.** Confirm that product name and price in cart match the values displayed on inventory page. | Cart displays Sauce Labs Backpack with matching name and price from inventory page. |
| TC-005 | negative / high | **Verify checkout fails when first name is missing.** Confirm that checkout validation requires first name field to be populated. | Checkout does not proceed; error message indicates first name is required. |
| TC-006 | negative / high | **Verify checkout fails when last name is missing.** Confirm that checkout validation requires last name field to be populated. | Checkout does not proceed; error message indicates last name is required. |
| TC-007 | negative / high | **Verify checkout fails when postal code is missing.** Confirm that checkout validation requires postal code field to be populated. | Checkout does not proceed; error message indicates postal code is required. |
| TC-008 | functional / critical | **Verify successful checkout with valid customer information.** Confirm that a user can complete the full checkout flow with valid information and receive order confirmation. | Order is successfully submitted and order confirmation page is displayed. |
| TC-009 | functional / medium | **Verify cart count updates when multiple products are added.** Confirm that cart count accurately reflects the total number of items added. | Cart count increments to 2 after adding two products. |
| TC-010 | functional / high | **Verify user can proceed from cart to checkout.** Confirm that user can navigate from shopping cart to checkout information entry page. | User is navigated to checkout information entry page with form fields for first name, last name, and postal code. |

**Coverage notes supplied by Clariti:**

> Test suite covers critical authentication flows (valid and locked-out users), complete shopping cart functionality (add to cart, cart display accuracy, cart count updates), and comprehensive checkout validation (individual required field validation and successful checkout). All tests use specified test credentials and data values. Tests avoid redundancy and focus on executable, observable outcomes without inventing requirements not present in the application.

**Review:** The separate required-field cases and cart comparison address the
feedback; the unsupported success-feedback and confirmation-summary expectations
are no longer present. The visible descriptions do not establish that accounts,
data, independent setup, or other populated fields are in the full saved steps.
The coverage claim of complete cart functionality is broader than the shown
cases: removal is not covered. Check full steps and behavior before concluding
whether these are actual test defects.

## Execution and issue record

### OBS-001: Repeated credential requests

**Status:** Open hypothesis. The user reports that, during execution of the
regenerated suite, Clariti asked for the standard user's password in TC-001,
asked permission to use the displayed locked-user credentials in TC-002, and
asked to confirm the displayed standard-user credentials in TC-003. The user
supplied the public demo credentials in response. Run ID, build, full test steps,
saved context, exact actions, and eventual verdicts have not yet been captured.

**Impact:** Repeated prompts interrupt a release suite and require the operator
to remain present. The proposed project context and regeneration feedback both
included these public credentials, but we have not verified what was saved or
available to the executor. Investigate context propagation and authorization
behavior before identifying a cause or proposing a fix.

**Verify after any fix:** Replay the same cases with the same confirmed saved
context. Check whether Clariti uses explicitly supplied demo credentials without
repeated prompts, while still requesting input when credentials or permission
are genuinely absent.

**Run evidence:** The completed SauceDemo run `6b0729a05f79aa3973c42198`
contains blocked sensitive-input actions in TC-001 through TC-006 and TC-008.
Saved TC-001 and TC-002 descriptions include the relevant public credentials;
whether these descriptions were supplied to the running agent still requires
investigation. The action log records the blocks but not the interactive prompt
messages themselves.

### OBS-001 implementation update — 2026-11-26

Source inspection confirmed two omissions: cloud test loading discarded the
description, and execution goals also omitted it. Generated descriptions contained
credentials and field setup. Both paths now preserve that information. Operator
answers now carry across tests within a suite invocation and are included in the
next test's instructions and allowed input sources. Earlier answers remain covered
by activity/conclusion and provider-debug redaction. No cross-run storage is added.

Three focused unit tests passed for preserving description data, passing previous
answers to later tests, and preventing cross-run leakage through the goal builder.
Python compilation and diff whitespace checks passed. The packaged DMG has not
been rebuilt and the live suite has not yet been replayed; OBS-001 remains awaiting
that verification. The separate empty-message and turn-limit failures are unchanged.

### OBS-002: Execution requests rejected

**Investigation and fix — 2026-11-28:** The packaged backend log shows zero
actions immediately before each of the five empty-message 400s: TC-001 turn 8,
TC-003 turn 4, TC-004 turn 3, TC-007 turn 2, and TC-008 turn 5. This matches the
source path: the executor calls `agent.step` with no tool IDs; that method built
an empty user content list when no guidance was pending.

`ClaudeComputerUseAgent.step` now supplies the current screenshot and an explicit
continuation instruction when no action results exist. It does not fabricate
tool results. Pending operator guidance is appended to this observation. Normal
tool results, including blocked-action error results, retain their existing
structure. The existing suite turn limit still bounds repeated continuations.

Regression tests exercise no-action continuation, continuation with guidance,
and normal successful/blocked tool results. All 17 backend tests passed, plus
Python compilation and diff checks. A rebuilt DMG and replay of the pilot suite
are still required for end-to-end verification.

**Status:** Confirmed in saved conclusions; cause not yet established. TC-001,
TC-003, TC-004, TC-007 and TC-008 ended with a provider 400 error stating that
user messages must have non-empty content. These are execution errors, not
evidence of defects in SauceDemo. Trace message construction and add a regression
test before selecting a fix. TC-005 was marked failed while its last conclusion
describes preparing the checkout form; determine why execution stopped before
the assertion.

### Run summary

Run `6b0729a05f79aa3973c42198` completed with 4 passed and 6 failed. TC-002,
TC-006, TC-009 and TC-010 were recorded as passed. TC-010 was recorded as
verified during TC-006 and has no independent action steps. TC-001, TC-003,
TC-004, TC-005, TC-007 and TC-008 were recorded as failed. These are Clariti's
recorded verdicts, not independently verified ground truth. Actions are saved
asynchronously, so missing or out-of-order step records are possible.

## Failed tests: saved activity and investigation

Source: `test_results` for run `6b0729a05f79aa3973c42198`, joined to
`test_cases` by ID. The activity below is a condensed timeline of saved steps;
it is not a screen recording. Step numbers are those saved by Clariti. No
screenshots or interactive question/answer transcript were found in these
records. Logs contain the agent's interpretations, which are not independently
verified observations of the site.

### TC-001 — Standard-user login

- **Expected:** Authenticate and display inventory.
- **Saved activity:** Step 1 clicked the login form. Steps 2 and 4 blocked
  sensitive input. Steps 3 and 5 report successful username and password field
  actions after operator interaction. No saved click on Login or confirmation of
  the inventory page follows.
- **Result:** Failed. Provider rejected `messages.16` because a user message had
  empty content. Request ID: `req_011ChQ8GZVzhcWnf1dT1zZXH`.
- **Why:** The provider request failed before a login verdict could be reached.
  The precise message-building path is not established from the saved steps.
- **Investigate:** Inspect `ClaudeComputerUseAgent.step` and the no-actions path
  in `backend/main.py` for empty user content; reproduce with a test. Separately
  inspect why source validation blocked credentials provided in the saved test
  description and whether the agent received that description.

### TC-003 — Add backpack to cart

- **Expected:** Add the backpack and increment cart count by one.
- **Saved activity:** Step 1 blocked an attempted sensitive entry (the recorded
  target mentions `locked_out_user`); step 2 was skipped because the earlier
  action in the batch failed. Steps 3–4 report entry into Username and Password
  after confirmation. No saved product selection or cart check follows.
- **Result:** Failed. Provider rejected `messages.8` for empty user content.
  Request ID: `req_011ChQ8WeJMgYq7ch5uut57u`.
- **Why:** Execution failed before the cart assertion; this is not evidence of
  a broken add-to-cart feature. The recorded target alone does not prove which
  value was entered or why it was selected.
- **Investigate:** Same message-construction issue as TC-001; also inspect how
  the agent recovers from the preceding locked-user test and how blocked batches
  and operator answers affect the next request.

### TC-004 — Cart product details

- **Expected:** Backpack name and price in the cart match inventory.
- **Saved activity:** Saved step 2 says the login page still showed the
  locked-out error and reports changing the username. Step 3 blocked a password
  entry. Step 1 is absent from the stored record. No saved cart comparison.
- **Result:** Failed. Provider rejected `messages.6` for empty user content.
  Request ID: `req_011ChQ8YiDK6A3QBMBoM1oZM`.
- **Why:** Execution failed before the cart could be checked. The missing first
  step limits reconstruction; step persistence is asynchronous in the code.
- **Investigate:** Same provider request issue; check whether asynchronous step
  writes can be lost or reordered and whether prior test state is reset or
  correctly recovered.

### TC-005 — Missing first-name validation

- **Expected:** With last name and postal code supplied, checkout must not
  proceed and must report that first name is required.
- **Saved activity:** The agent spent many actions clearing the previous locked
  login state and handling password-manager popups. A credential entry was
  blocked at step 6. Later actions report successful login, adding the backpack,
  opening the cart, and clicking Checkout. The final saved conclusion describes
  an empty checkout form and an intention to fill the other fields. Saved steps
  1 and 7 are absent; 27 steps are stored, numbered through 29.
- **Result:** Failed, with the unfinished intention as the conclusion. No saved
  form submission or missing-first-name error proves the assertion was tested.
- **Why:** The packaged app's local backend log shows execution reached turn 30,
  performed the Checkout click, and immediately marked the test failed. The
  corresponding loop in the current source allows 30 turns, supporting turn-limit
  exhaustion as the stop reason; the log has no explicit exhaustion message.
  Turns 1 and 7 were screenshot actions, explaining the missing step numbers for
  this case. Saved activity reports repeated password-manager interference, but
  no screenshot recording is available to independently verify it.
- **Investigate / fix direction:** Confirm the installed build matches this
  source. Reproduce the turn-limit outcome and report it explicitly as incomplete
  instead of using an unfinished thought as a product failure. Review how setup,
  prior state, input requests and browser popups consume the turn budget; assess
  recovery improvements and an appropriate limit. Preserve an explicit stop
  reason and sufficient evidence for later diagnosis.

### TC-007 — Missing postal-code validation

- **Expected:** With first and last name filled, empty postal code blocks
  checkout and produces the relevant error.
- **Saved activity:** Step 1 reports the checkout form still in the state left
  by the previous test and attempts to fill Last Name. No saved clearing of the
  postal code, submission, or validation result follows.
- **Result:** Failed. Provider rejected `messages.4` for empty user content.
  Request ID: `req_011ChQ95Udr94J7csq7Zymi3`.
- **Why:** The provider error interrupted setup before the test assertion.
- **Investigate:** Same empty-message path; also review state preparation
  between validation tests and ensure the intended field is empty before submit.

### TC-008 — Successful checkout

- **Expected:** Complete checkout and show order confirmation.
- **Saved activity:** Step 1 reports a checkout form with a previous Last Name
  error. Step 2 blocked a last-name entry. Step 3 reports an attempted field
  update after operator input. No saved submit or confirmation follows.
- **Result:** Failed. Provider rejected `messages.10` for empty user content.
  Request ID: `req_011ChQ99kLGxc3nxWyurw12k`.
- **Why:** The provider error interrupted checkout before completion. It does
  not establish a checkout defect.
- **Investigate:** Same message issue and source validation. Check whether test
  data provided in saved descriptions is available to the agent, and whether
  field values and error state from prior tests are handled correctly.

### Shared code leads and verification

- `backend/agents/claude_computer_use_agent.py`, `step`: builds a user message
  from tool results; with no tool IDs and no guidance its content is an empty
  list. `backend/main.py` has a path that can call `step` with no IDs. This is a
  credible mechanism for the reported 400s, but the saved database records do
  not prove that it produced each rejected message. Reproduce before fixing.
- `backend/main.py`, suite execution: the constructed primary goal includes
  title, goal and expected result, but not the saved test `description`, where
  the generated suite put account details and setup. Allowed input sources are
  derived from the system prompt and goal plus operator answers. Inspect the
  actual execution context and run build to establish which supplied values
  were available. Operator answers are collected per test, so do not assume an
  answer to one test is available to the next.
- After a fix, rerun the same saved suite and compare each case's outcome,
  prompts, actions and evidence. Add regression coverage for empty messages,
  sourced values, independent setup, and explicit incomplete outcomes as
  appropriate to the confirmed causes.

For each additional meaningful observation, copy this template and link it to
the relevant case and saved run:

```text
Observation ID / status: [open hypothesis, confirmed, or disproved]
Test case / run / build:
Starting state and setup:
Requirement or expected behavior:
Original Clariti output and steps:
Actual site behavior and Clariti actions:
Clariti verdict and evidence:
Our assessment and impact:
Evidence location: [run link, screenshot, notes, etc.]
Reproduction steps:
Investigation / likely cause: [unknown until investigated]
Change made: [none yet]
Verification after change: [replay original inputs and compare]
```

Keep generation, execution, and verdict observations distinct when the evidence
supports that distinction. Record the app version, target environment, and any
changed inputs when known so a later replay is comparable.
