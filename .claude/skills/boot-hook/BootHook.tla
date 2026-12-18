------------------------------ MODULE BootHook ------------------------------
EXTENDS Integers, FiniteSets

UI_FILES == 1..6
ApplyPCs == {"capture_fg", "bind_ui", "patch_tv", "restart_settings",
             "restart_sam", "restore_fg", "final_check",
             "finish_ok_rm", "finish_ok_sync"}

VARIABLES
    pc,
    pending,
    disabled,
    mounted,
    tvstate,
    tvok,
    ui_index,
    active_apply,
    interrupted,
    result

vars == <<pc, pending, disabled, mounted, tvstate, tvok, ui_index,
          active_apply, interrupted, result>>

CheckOk == mounted = UI_FILES /\ tvstate = "live"
Applied == CheckOk /\ tvok
Stock == mounted = {} /\ tvstate = "none" /\ tvok

Init ==
    /\ pc = "start"
    /\ pending = FALSE
    /\ disabled = FALSE
    /\ mounted = {}
    /\ tvstate = "none"
    /\ tvok = TRUE
    /\ ui_index = 0
    /\ active_apply = FALSE
    /\ interrupted = FALSE
    /\ result = "running"

Start ==
    /\ pc = "start"
    /\ IF disabled
       THEN /\ pc' = "done"
            /\ result' = "disabled"
            /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, ui_index,
                           active_apply, interrupted>>
       ELSE /\ pc' = "active_check"
            /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, ui_index,
                           active_apply, interrupted, result>>

ActiveCheck ==
    /\ pc = "active_check"
    /\ IF CheckOk
       THEN /\ pc' = "done"
            /\ pending' = FALSE
            /\ active_apply' = FALSE
            /\ interrupted' = FALSE
            /\ result' = "already-active"
            /\ UNCHANGED <<disabled, mounted, tvstate, tvok, ui_index>>
       ELSE /\ pc' = "pending_check"
            /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, ui_index,
                           active_apply, interrupted, result>>

PendingCheck ==
    /\ pc = "pending_check"
    /\ IF pending
       THEN /\ pc' = "unbind_ui"
            /\ ui_index' = 1
       ELSE /\ pc' = "validate"
            /\ ui_index' = ui_index
    /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok,
                  active_apply, interrupted, result>>

MarkPending ==
    /\ pc = "validate"
    /\ pc' = "capture_fg"
    /\ pending' = TRUE
    /\ active_apply' = TRUE
    /\ UNCHANGED <<disabled, mounted, tvstate, tvok, ui_index, interrupted, result>>

CaptureFg ==
    /\ pc = "capture_fg"
    /\ pc' = "bind_ui"
    /\ ui_index' = 1
    /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, active_apply,
                  interrupted, result>>

BindStep ==
    /\ pc = "bind_ui"
    /\ ui_index \in UI_FILES
    /\ IF ui_index \in mounted
       THEN /\ ui_index' = ui_index + 1
            /\ UNCHANGED <<pc, pending, disabled, mounted, tvstate, tvok,
                           active_apply, interrupted, result>>
       ELSE /\ \/ /\ mounted' = mounted \cup {ui_index}
                     /\ ui_index' = ui_index + 1
                     /\ UNCHANGED <<pc, pending, disabled, tvstate, tvok,
                                    active_apply, interrupted, result>>
                  \/ /\ pc' = "unbind_ui"
                     /\ ui_index' = 1
                     /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok,
                                    active_apply, interrupted, result>>

BindFinished ==
    /\ pc = "bind_ui"
    /\ ui_index = 7
    /\ pc' = "patch_tv"
    /\ ui_index' = 0
    /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, active_apply,
                  interrupted, result>>

PatchStep ==
    /\ pc = "patch_tv"
    /\ IF tvstate = "live"
       THEN /\ pc' = "restart_settings"
            /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, ui_index,
                           active_apply, interrupted, result>>
       ELSE IF tvstate = "partial"
       THEN /\ pc' = "unbind_ui"
            /\ ui_index' = 1
            /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, active_apply,
                           interrupted, result>>
       ELSE /\ \/ /\ tvstate' = "live"
                     /\ tvok' = TRUE
                     /\ pc' = "restart_settings"
                     /\ UNCHANGED <<pending, disabled, mounted, ui_index,
                                    active_apply, interrupted, result>>
                  \/ /\ tvstate' = "none"
                     /\ tvok' = TRUE
                     /\ pc' = "unbind_ui"
                     /\ ui_index' = 1
                     /\ UNCHANGED <<pending, disabled, mounted, active_apply,
                                    interrupted, result>>
                  \/ /\ tvstate' = "partial"
                     /\ tvok' = TRUE
                     /\ pc' = "unbind_ui"
                     /\ ui_index' = 1
                     /\ UNCHANGED <<pending, disabled, mounted, active_apply,
                                    interrupted, result>>
                  \/ /\ tvstate' = "none"
                     /\ tvok' = FALSE
                     /\ pc' = "unbind_ui"
                     /\ ui_index' = 1
                     /\ UNCHANGED <<pending, disabled, mounted, active_apply,
                                    interrupted, result>>

RestartSettings ==
    /\ pc = "restart_settings"
    /\ pc' = "restart_sam"
    /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, ui_index,
                  active_apply, interrupted, result>>

RestartSam ==
    /\ pc = "restart_sam"
    /\ pc' = "restore_fg"
    /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, ui_index,
                  active_apply, interrupted, result>>

RestoreAndSleep ==
    /\ pc = "restore_fg"
    /\ pc' = "final_check"
    /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, ui_index,
                  active_apply, interrupted, result>>

FinalCheck ==
    /\ pc = "final_check"
    /\ IF tvstate = "live"
       THEN /\ pc' = "finish_ok_rm"
            /\ active_apply' = FALSE
            /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, ui_index,
                           interrupted, result>>
       ELSE /\ pc' = "unbind_ui"
            /\ ui_index' = 1
            /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, active_apply,
                           interrupted, result>>

UnbindStep ==
    /\ pc = "unbind_ui"
    /\ ui_index \in UI_FILES
    /\ mounted' = mounted \ {ui_index}
    /\ ui_index' = ui_index + 1
    /\ UNCHANGED <<pc, pending, disabled, tvstate, tvok, active_apply,
                  interrupted, result>>

UnbindFinished ==
    /\ pc = "unbind_ui"
    /\ ui_index = 7
    /\ pc' = "fd_write_disabled"
    /\ ui_index' = 0
    /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, active_apply,
                  interrupted, result>>

FDWriteDisabled ==
    /\ pc = "fd_write_disabled"
    /\ disabled' = TRUE
    /\ active_apply' = FALSE
    /\ interrupted' = FALSE
    /\ pc' = "fd_sync_disabled"
    /\ UNCHANGED <<pending, mounted, tvstate, tvok, ui_index, result>>

FDSyncDisabled ==
    /\ pc = "fd_sync_disabled"
    /\ pc' = "fd_rm_pending"
    /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, ui_index,
                  active_apply, interrupted, result>>

FDRmPending ==
    /\ pc = "fd_rm_pending"
    /\ pending' = FALSE
    /\ pc' = "fd_sync_done"
    /\ UNCHANGED <<disabled, mounted, tvstate, tvok, ui_index, active_apply,
                  interrupted, result>>

FDSyncDone ==
    /\ pc = "fd_sync_done"
    /\ pc' = "done"
    /\ result' = "disabled"
    /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, ui_index,
                  active_apply, interrupted>>

FinishOkRm ==
    /\ pc = "finish_ok_rm"
    /\ pending' = FALSE
    /\ pc' = "finish_ok_sync"
    /\ UNCHANGED <<disabled, mounted, tvstate, tvok, ui_index, active_apply,
                  interrupted, result>>

FinishOkDone ==
    /\ pc = "finish_ok_sync"
    /\ pc' = "done"
    /\ result' = "applied"
    /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, ui_index,
                  active_apply, interrupted>>

Crash ==
    /\ pc \notin {"done", "crashed"}
    /\ pc' = "crashed"
    /\ interrupted' = (interrupted \/ active_apply)
    /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, ui_index,
                  active_apply, result>>

Reboot ==
    /\ pc \in {"crashed", "done"}
    /\ pc' = "start"
    /\ mounted' = {}
    /\ tvstate' = "none"
    /\ tvok' = TRUE
    /\ result' = "running"
    /\ UNCHANGED <<pending, disabled, ui_index, active_apply, interrupted>>

Rerun ==
    /\ pc \in {"crashed", "done"}
    /\ pc' = "start"
    /\ result' = "running"
    /\ UNCHANGED <<pending, disabled, mounted, tvstate, tvok, ui_index,
                  active_apply, interrupted>>

Next ==
    \/ Start
    \/ ActiveCheck
    \/ PendingCheck
    \/ MarkPending
    \/ CaptureFg
    \/ BindStep
    \/ BindFinished
    \/ PatchStep
    \/ RestartSettings
    \/ RestartSam
    \/ RestoreAndSleep
    \/ FinalCheck
    \/ UnbindStep
    \/ UnbindFinished
    \/ FDWriteDisabled
    \/ FDSyncDisabled
    \/ FDRmPending
    \/ FDSyncDone
    \/ FinishOkRm
    \/ FinishOkDone
    \/ Crash
    \/ Reboot
    \/ Rerun

ExitAllOrNothing ==
    pc = "done" => Applied \/ Stock

InterruptedNoReapply ==
    interrupted => pc \notin ApplyPCs

TvserviceResponsiveOnExit ==
    pc = "done" => tvok

NoPartialPatchOnExit ==
    pc = "done" => tvstate /= "partial"

DisabledFinality ==
    disabled => pc \notin ApplyPCs

Spec == Init /\ [][Next]_vars

=============================================================================
