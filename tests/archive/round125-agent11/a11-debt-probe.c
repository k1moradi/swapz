/* Round 124 A11: bounded, host-only execution of the genuine pinned debt helpers.
 * This fixture models native owners; it cannot prove kernel callback scheduling. */
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
typedef uint64_t u64;
struct bio { int unused; };
#define SWAPZ_TERMINAL_HOST_TEST 1
#define SWAPZ_ROUND104_INTEGRATION_TEST 1
#include <linux/swapz_trial_debt.h>
static unsigned cases;
static void old_callback(struct bio *bio) { (void)bio; }
static void verify(bool condition) { assert(condition); ++cases; }
int main(void) {
    struct swapz_trial_debt debt = {0};
    struct bio original = {0}, foreign = {0};
    int sio = 0, other_sio = 0;
    void (*callback)(struct bio *) = NULL;
    verify(!swapz_trial_debt_find(&debt, &sio, SWAPZ_TRIAL_MM));
    verify(!swapz_trial_debt_find(&debt, &original, SWAPZ_TRIAL_DM));
    u64 mm_ticket = swapz_trial_debt_retain(&debt, &sio, SWAPZ_TRIAL_MM, NULL);
    verify(mm_ticket && swapz_trial_debt_find(&debt, &sio, SWAPZ_TRIAL_MM));
    verify(!swapz_trial_debt_find(&debt, &other_sio, SWAPZ_TRIAL_MM));
    verify(!swapz_trial_debt_find(&debt, &original, SWAPZ_TRIAL_DM));
    u64 dm_ticket = swapz_trial_debt_retain(&debt, &original, SWAPZ_TRIAL_DM, old_callback);
    verify(dm_ticket && dm_ticket != mm_ticket);
    verify(swapz_trial_debt_find(&debt, &original, SWAPZ_TRIAL_DM)->endio == old_callback);
    verify(!swapz_trial_debt_find(&debt, &foreign, SWAPZ_TRIAL_DM));
    verify(swapz_trial_debt_take(&debt, &original, SWAPZ_TRIAL_DM, &callback) == dm_ticket);
    verify(callback == old_callback);
    verify(!swapz_trial_debt_find(&debt, &original, SWAPZ_TRIAL_DM));
    verify(swapz_trial_debt_find(&debt, &sio, SWAPZ_TRIAL_MM));
    verify(swapz_trial_debt_put(&debt, dm_ticket, SWAPZ_TRIAL_DM));
    verify(!debt.fault && debt.count == 1);
    verify(swapz_trial_debt_take(&debt, &sio, SWAPZ_TRIAL_MM, NULL) == mm_ticket);
    verify(!swapz_trial_debt_find(&debt, &sio, SWAPZ_TRIAL_MM));
    verify(swapz_trial_debt_put(&debt, mm_ticket, SWAPZ_TRIAL_MM));
    verify(!debt.fault && !debt.count);
    debt = (struct swapz_trial_debt){0};
    u64 duplicate_ticket = swapz_trial_debt_retain(&debt, &sio, SWAPZ_TRIAL_MM, NULL);
    verify(duplicate_ticket != 0);
    verify(!swapz_trial_debt_retain(&debt, &sio, SWAPZ_TRIAL_MM, NULL) && debt.fault);
    debt = (struct swapz_trial_debt){0};
    verify(!swapz_trial_debt_retain(&debt, NULL, SWAPZ_TRIAL_DM, NULL) && debt.fault);
    debt = (struct swapz_trial_debt){0};
    u64 wrong_kind_ticket = swapz_trial_debt_retain(&debt, &original, SWAPZ_TRIAL_DM, old_callback);
    verify(wrong_kind_ticket != 0);
    verify(!swapz_trial_debt_put(&debt, wrong_kind_ticket, SWAPZ_TRIAL_DM));
    verify(debt.fault); /* putting an attached ticket is a fault, not an ACK */
    debt = (struct swapz_trial_debt){0};
    const void *synthetic_owners[SWAPZ_TRIAL_DEBT_SLOTS] = {0};
    for (unsigned index = 0; index < SWAPZ_TRIAL_DEBT_SLOTS; ++index) {
        synthetic_owners[index] = &synthetic_owners[index];
        assert(swapz_trial_debt_retain(&debt, synthetic_owners[index], SWAPZ_TRIAL_MM, NULL));
    }
    verify(debt.count == SWAPZ_TRIAL_DEBT_SLOTS);
    int extra_owner = 0;
    verify(!swapz_trial_debt_retain(&debt, &extra_owner, SWAPZ_TRIAL_MM, NULL) && debt.fault);
    printf("PASS %u exact debt helper assertions; 192-slot saturation checked\n", cases);
    return 0;
}
