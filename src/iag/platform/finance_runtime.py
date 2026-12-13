"""Test-instance lifecycle/save seam. No HTTP, action or Edition registration.

Native's registration pins the HMAC-checked server envelope; Native does not
possess the server HMAC key. A durable (branch, sequence) sidecar links the full
batch digest to independently read bank cells and country cash in the save.
"""
from copy import deepcopy
from decimal import Decimal as D
from hashlib import sha256
import secrets
import json
import time

from iag.finance.ledger import LedgerError
from iag.finance.market import Market, digest
from iag.finance.mod_bank import checked_project, verify

BUILD = 'sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38'


def scope_fields(scope):
    return (scope.subject, sha256(scope.campaign_id.encode()).hexdigest(),
            scope.identity_hash, str(scope.world_generation), str(scope.branch),
            scope.window, str(scope.grant_epoch), scope.batch_digest, scope.signature)


class FinanceRuntimeBridge:
    def __init__(self, service, port, reader, *, layout):
        self.service, self.port, self.reader = service, port, reader
        self.layout = deepcopy(layout)
        self.lifecycle = None
        self.ns = service.ns + '/native_bridge'

    def observe(self, scope, *, write_allowed):
        """Owner calls on every Native lifecycle observation, including menus.

        Absence/unconfirmed guard invalidates grants. Saves never establish
        single-player admission; only the live Native handshake does that.
        """
        identity = None if scope is None or not write_allowed else (
            scope.campaign_id, digest(scope.identity.model_dump(mode='json')),
            scope.world_generation, scope.identity.build_id)
        if identity != self.lifecycle:
            self.service.world_changed()
            self.lifecycle = identity
        return identity is not None

    def refresh(self):
        try:
            scope, allowed = self.port.lifecycle(self.service.controller)
        except Exception:
            self.observe(None, write_allowed=False)
            raise
        return self.observe(scope, write_allowed=allowed)

    def _read(self, path):
        state=self.reader(path)
        if state.get('campaign_id')!=self.service.market.ledger.campaign:
            raise LedgerError('native_save_campaign_mismatch')
        return state

    def confirm_world(self, scope, window, path, *, restored_market, sequence):
        if (self.lifecycle is None or scope.identity.build_id != BUILD or
            self.lifecycle != (scope.campaign_id, digest(scope.identity.model_dump(mode='json')),
                               scope.world_generation, scope.identity.build_id)):
            raise LedgerError('native_lifecycle_not_confirmed')
        state = self._read(path)
        verify(restored_market, self.layout, state,
               branch=restored_market.ledger.active_branch, sequence=sequence)
        self.service.confirm_world(scope, window, source_save_hash=state['sha256'],
            observed_projection=self.service.projection(restored_market),
            restored_market=restored_market)
        self.service.store.put(self.ns, 'checkpoint', {'sequence': sequence,
            'branch': restored_market.ledger.active_branch, 'save': state['sha256'],
            'market': restored_market.to_record()})

    def publish(self, bid, scope, window, *, state, capacities):
        self.refresh()
        if self.service.binding is None or self.service.controller is None:
            raise LedgerError('native_reconfirmation_required')
        row = self.service.records[bid]
        checkpoint = self.service.store.get(self.ns, 'checkpoint')
        if checkpoint is None or self.lifecycle is None:
            raise LedgerError('native_checkpoint_missing')
        before = self.service.market
        candidate = Market.from_record(row['candidate'])
        branch, expected = checkpoint['branch'], checkpoint['sequence']
        saved_book = Market.from_record(checkpoint['market'])
        old, _ = checked_project(saved_book, self.layout)
        new, layout = checked_project(candidate, self.layout)
        patches = [(i, old[i], new[i]) for i in old if old[i] != new[i]]
        cash = []
        for aid, account in before.ledger.accounts.items():
            if account.kind != 'country':
                continue
            delta = candidate.ledger.cash.get(aid, D(0)) - before.ledger.cash.get(aid, D(0))
            if not delta:
                continue
            units = delta * 1000
            if units != int(units):
                raise LedgerError('native_cash_precision')
            cash.append((account.country_ref, int(before.ledger.cash[aid]*1000),
                         max(0, -int(units)), max(0, int(units)), int(capacities[aid]*1000)))
        cash_countries = [leg[0] for leg in cash]
        bank_slots = [patch[0] for patch in patches]
        verify(saved_book, self.layout, state, branch=branch, sequence=expected,
               cash_countries=cash_countries, bank_slots=bank_slots)
        if any(saved_book.ledger.cash.get(aid, D(0)) != before.ledger.cash.get(aid, D(0))
               for aid, account in before.ledger.accounts.items()
               if account.kind == 'country' and account.country_ref in cash_countries):
            raise LedgerError('native_cash_changed_since_save')
        # Refuse rather than split an atomic financial batch into multiple effects.
        if len(patches) > 32 or len(cash) > 4 or scope.branch != branch:
            raise LedgerError('native_batch_capacity')
        actor = self.service.controller.identity.country_id  # routing identity only
        wire = [101, expected+1, expected, branch, branch, len(patches), len(cash), 0, actor, actor]
        for patch in patches:
            wire.extend(patch)
        for leg in cash:
            wire.extend(leg)
        registration = {'batch_id': bid, 'digest': row['digest'], 'branch': branch,
            'sequence': expected+1, 'layout': layout, 'wire': wire,
            'cash_countries': cash_countries, 'bank_slots': bank_slots,
            'scope': scope_fields(scope), 'token': secrets.token_hex(32),
            'native_bind_request_id':'finance-bind-'+secrets.token_hex(8),
            'native_publish_request_id':'finance-publish-'+secrets.token_hex(8)}

        def transport(envelope):
            if envelope['digest'] != registration['digest']:
                raise LedgerError('native_envelope_changed')
            # FinancePlatform has checked the HMAC/current authority and persisted
            # its publishing claim before invoking this one transport callback.
            self.service.store.put(self.ns, bid, registration)
            accepted = self.port.register(registration, self.service.controller)
            if accepted != 'confirmed':
                return 'rejected' if accepted == 'rejected' else 'unknown'
            return self.port.publish(registration, self.service.controller)

        return self.service.publish(bid, scope, window, transport,
            current_projection=self.service.projection(before), capacities=capacities)

    def confirm_save(self, bid, path):
        self.refresh()
        pending = self.service.store.get(self.ns, bid)
        row = self.service.records[bid]
        if pending is None or pending['digest'] != row['digest']:
            raise LedgerError('native_sidecar_missing')
        state = self._read(path)
        candidate = Market.from_record(row['candidate'])
        verify(candidate, pending['layout'], state,
               branch=pending['branch'], sequence=pending['sequence'],
               cash_countries=pending['cash_countries'], bank_slots=pending['bank_slots'])
        receipt = self.service.confirm_by_save(bid, source_save_hash=state['sha256'],
            marker=pending['digest'], observed_projection=self.service.projection(candidate))
        self.layout = pending['layout']
        self.service.store.put(self.ns, 'checkpoint', {
            'branch': pending['branch'], 'sequence': pending['sequence'], 'save': state['sha256'],
            'market': candidate.to_record()})
        return receipt


class LabNativePort:
    """Only the disposable loader test DLL accepts these fixed operations."""
    def __init__(self, client, *, log_path=None):
        self.client = client
        self.calls = []
        self.log_path = log_path

    def lifecycle(self, controller):
        if controller is None:
            raise LedgerError('native_reconfirmation_required')
        frame=self.client.session_identity(request_id='finance-lifecycle-'+secrets.token_hex(8))
        guard=self.client.inspect_multiplayer_guard()
        if frame['process_id']!=controller.identity.process_id:
            raise LedgerError('native_process_changed')
        scope=controller.model_copy(update={
            'world_generation':frame['world_generation'],
            'identity':controller.identity.model_copy(update={'world_identity':frame['world_identity'],
                                                               'country_id':frame['country_id']})})
        return scope, guard['write_allowed'] and frame['paused']

    def _call(self, operation, registration, controller):
        begin=time.perf_counter_ns()
        frame = self.client.session_identity(request_id='finance-frame-'+secrets.token_hex(8))
        if (frame['world_identity'] != controller.identity.world_identity or
            frame['process_id'] != controller.identity.process_id or
            frame.get('world_generation') != controller.world_generation or not frame['paused']):
            raise LedgerError('native_observation_changed')
        request_id=registration['native_bind_request_id' if operation=='finance_system_bind' else 'native_publish_request_id']
        request_begin=time.perf_counter_ns()
        result = self.client._request(request_id=request_id,
            action='research_session', country_id=controller.identity.country_id,
            target_fields=(operation, str(frame['world_identity']), str(controller.identity.instance_id),
                           str(frame['game_date']), registration['token'],
                           *registration['scope'], *(str(x) for x in registration['wire'])))
        self.calls.append({'operation':operation,'request_id':request_id,
            'client_start_ns':begin,'client_request_ns':request_begin,'client_end_ns':time.perf_counter_ns(),
            'outcome':result.outcome.value,'detail':result.detail,
            'native':json.loads(result.target_echo) if result.target_echo.startswith('{') else None,
            'game_date':frame['game_date'],'paused_before':frame['paused'],
            'generation':controller.world_generation,'batch_digest':registration['scope'][7],
            'wire_integer_count':len(registration['wire'])})
        if self.log_path is not None:
            with self.log_path.open('a',encoding='utf-8') as log:
                log.write(json.dumps(self.calls[-1])+'\n')
        return result.outcome.value

    def register(self, registration, controller):
        return self._call('finance_system_bind', registration, controller)

    def publish(self, registration, controller):
        result = self._call('finance_system_publish', registration, controller)
        return 'accepted' if result == 'pending' else result
