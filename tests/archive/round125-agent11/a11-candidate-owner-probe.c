/* Round 124 A11: isolated exact R123 candidate debt helper with modeled RCU/gate.
 * Source test only: no kernel scheduling, DMA or physical I/O. */
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
typedef uint64_t u64;
typedef uint32_t u32;
#define SWAPZ_TERMINAL_HOST_TEST 1
#define SWAPZ_ROUND104_INTEGRATION_TEST 1
struct bio { void (*bi_end_io)(struct bio *); };
#include <linux/swapz_trial_debt.h>
struct swapz_ordinary_origin {
    u64 scope_identity, session, table_epoch, registration_epoch;
    u64 area_epoch, target, slot, operation;
    u32 swap_type, operation_kind;
};
struct swapz_mm_trial_scope {
    u64 identity, session, table_epoch, registration_epoch;
    u64 area_epoch, target_epoch;
    u32 swap_type;
};
static struct swapz_mm_trial_scope scope;
static const struct swapz_mm_trial_scope *swapz_mm_scope, *swapz_mm_capture_scope;
static struct swapz_trial_debt swapz_mm_terminal_debt;
static bool swapz_mm_terminal_closed;
static int swapz_mm_terminal_gate;
static u64 actual_area_epoch;
#define rcu_read_lock() ((void)0)
#define rcu_read_unlock() ((void)0)
#define rcu_dereference(ptr) (ptr)
#define spin_lock_irqsave(lock, flags) do { (void)(lock); (flags) = 0; } while (0)
#define spin_unlock_irqrestore(lock, flags) do { (void)(lock); (void)(flags); } while (0)
static u64 swapz_mm_trial_area_epoch(u32 type) {
    return type == scope.swap_type ? actual_area_epoch : 0;
}
static void original_callback(struct bio *bio) { (void)bio; }
static void swapz_mm_trial_dm_endio(struct bio *bio) { (void)bio; }
/* Exact archived R123 candidate C, only surrounding kernel services are modeled. */
static bool swapz_mm_ordinary_debt_retained(const void *owner,
    const struct swapz_ordinary_origin *origin, enum swapz_trial_debt_kind kind)
{
    const struct swapz_mm_trial_scope *scope;
    unsigned long flags;
    bool retained;

    rcu_read_lock();
    spin_lock_irqsave(&swapz_mm_terminal_gate, flags);
    scope = rcu_dereference(swapz_mm_capture_scope);
    retained = scope && scope == rcu_dereference(swapz_mm_scope) &&
               !swapz_mm_terminal_closed && !swapz_mm_terminal_debt.fault &&
               scope->identity == origin->scope_identity &&
               scope->session == origin->session &&
               scope->table_epoch == origin->table_epoch &&
               scope->registration_epoch == origin->registration_epoch &&
               scope->area_epoch == origin->area_epoch &&
               scope->target_epoch == origin->target &&
               scope->swap_type == origin->swap_type &&
               swapz_mm_trial_area_epoch(scope->swap_type) == scope->area_epoch &&
               swapz_trial_debt_find(&swapz_mm_terminal_debt, owner, kind);
    spin_unlock_irqrestore(&swapz_mm_terminal_gate, flags);
    rcu_read_unlock();
    return retained;
}
static bool swapz_mm_ordinary_sio_retained(const void *sio,
    const struct swapz_ordinary_origin *origin)
{
    return swapz_mm_ordinary_debt_retained(sio, origin, SWAPZ_TRIAL_MM);
}
static bool swapz_mm_ordinary_dm_retained(const struct bio *bio,
    const struct swapz_ordinary_origin *origin)
{
    return bio->bi_end_io == swapz_mm_trial_dm_endio &&
           swapz_mm_ordinary_debt_retained(bio, origin, SWAPZ_TRIAL_DM);
}
static unsigned checks;
#define EXPECT(expression) do { assert(expression); ++checks; } while (0)
int main(void)
{
    struct bio original = {.bi_end_io=swapz_mm_trial_dm_endio};
    struct bio unrelated = {.bi_end_io=swapz_mm_trial_dm_endio};
    int sio = 0, wrong_sio = 0;
    scope = (struct swapz_mm_trial_scope){.identity=1,.session=2,.table_epoch=3,
        .registration_epoch=4,.area_epoch=5,.target_epoch=6,.swap_type=7};
    swapz_mm_scope = swapz_mm_capture_scope = &scope;
    actual_area_epoch = 5;
    struct swapz_ordinary_origin origin = {.scope_identity=1,.session=2,
        .table_epoch=3,.registration_epoch=4,.area_epoch=5,.target=6,
        .swap_type=7,.slot=1,.operation=99,.operation_kind=2};
    EXPECT(!swapz_mm_ordinary_sio_retained(&sio,&origin));
    EXPECT(!swapz_mm_ordinary_dm_retained(&original,&origin));
    u64 mm_ticket=swapz_trial_debt_retain(&swapz_mm_terminal_debt,&sio,SWAPZ_TRIAL_MM,NULL);
    EXPECT(mm_ticket!=0);
    EXPECT(swapz_mm_ordinary_sio_retained(&sio,&origin));
    EXPECT(!swapz_mm_ordinary_sio_retained(&wrong_sio,&origin));
    EXPECT(!swapz_mm_ordinary_dm_retained(&original,&origin));
    u64 dm_ticket=swapz_trial_debt_retain(&swapz_mm_terminal_debt,&original,SWAPZ_TRIAL_DM,original_callback);
    EXPECT(dm_ticket!=0);
    EXPECT(swapz_mm_ordinary_sio_retained(&sio,&origin));
    EXPECT(swapz_mm_ordinary_dm_retained(&original,&origin));
    EXPECT(!swapz_mm_ordinary_dm_retained(&unrelated,&origin));
    original.bi_end_io=original_callback;
    EXPECT(!swapz_mm_ordinary_dm_retained(&original,&origin));
    original.bi_end_io=swapz_mm_trial_dm_endio;
    EXPECT(swapz_mm_ordinary_dm_retained(&original,&origin));
    struct swapz_ordinary_origin changed=origin;
    changed.scope_identity++;
    EXPECT(!swapz_mm_ordinary_sio_retained(&sio,&changed));
    changed=origin; changed.session++;
    EXPECT(!swapz_mm_ordinary_dm_retained(&original,&changed));
    changed=origin; changed.table_epoch++;
    EXPECT(!swapz_mm_ordinary_sio_retained(&sio,&changed));
    changed=origin; changed.registration_epoch++;
    EXPECT(!swapz_mm_ordinary_sio_retained(&sio,&changed));
    changed=origin; changed.area_epoch++;
    EXPECT(!swapz_mm_ordinary_sio_retained(&sio,&changed));
    changed=origin; changed.target++;
    EXPECT(!swapz_mm_ordinary_sio_retained(&sio,&changed));
    changed=origin; changed.swap_type++;
    EXPECT(!swapz_mm_ordinary_sio_retained(&sio,&changed));
    actual_area_epoch++;
    EXPECT(!swapz_mm_ordinary_dm_retained(&original,&origin));
    actual_area_epoch--;
    swapz_mm_terminal_closed=true;
    EXPECT(!swapz_mm_ordinary_sio_retained(&sio,&origin));
    swapz_mm_terminal_closed=false;
    swapz_mm_terminal_debt.fault=true;
    EXPECT(!swapz_mm_ordinary_dm_retained(&original,&origin));
    swapz_mm_terminal_debt.fault=false;
    swapz_mm_capture_scope=NULL;
    EXPECT(!swapz_mm_ordinary_sio_retained(&sio,&origin));
    swapz_mm_capture_scope=&scope;
    struct swapz_mm_trial_scope other_scope=scope;
    swapz_mm_scope=&other_scope;
    EXPECT(!swapz_mm_ordinary_dm_retained(&original,&origin));
    swapz_mm_scope=&scope;
    EXPECT(swapz_mm_ordinary_dm_retained(&original,&origin));
    EXPECT(swapz_trial_debt_take(&swapz_mm_terminal_debt,&original,SWAPZ_TRIAL_DM,NULL)==dm_ticket);
    EXPECT(!swapz_mm_ordinary_dm_retained(&original,&origin));
    EXPECT(swapz_mm_ordinary_sio_retained(&sio,&origin));
    EXPECT(swapz_trial_debt_put(&swapz_mm_terminal_debt,dm_ticket,SWAPZ_TRIAL_DM));
    EXPECT(swapz_mm_ordinary_sio_retained(&sio,&origin));
    EXPECT(swapz_trial_debt_take(&swapz_mm_terminal_debt,&sio,SWAPZ_TRIAL_MM,NULL)==mm_ticket);
    EXPECT(!swapz_mm_ordinary_sio_retained(&sio,&origin));
    EXPECT(swapz_trial_debt_put(&swapz_mm_terminal_debt,mm_ticket,SWAPZ_TRIAL_MM));
    EXPECT(!swapz_mm_terminal_debt.fault && !swapz_mm_terminal_debt.count);
    printf("PASS %u isolated candidate owner checks; actual pinned debt primitives\n",checks);
    return 0;
}
