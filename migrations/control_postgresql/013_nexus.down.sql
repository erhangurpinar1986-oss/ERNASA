-- NEXUS 12 geri alma. Görüşme, maliyet veya ret listesi kaydı varsa ÇALIŞMAZ: bu kayıtlar mevzuat ve
-- finans izlenebilirliği için korunur. Üretimde çalıştırılmamalıdır; geri dönüş için önceki dağıtıma
-- dönmek yeterlidir (eski kod nexus_ tablolarını yok sayar).
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM ernasa_control.nexus_calls)
       OR EXISTS (SELECT 1 FROM ernasa_control.nexus_costs)
       OR EXISTS (SELECT 1 FROM ernasa_control.nexus_suppressions) THEN
        RAISE EXCEPTION 'NEXUS görüşme/maliyet/ret kaydı var; geri alma durduruldu.';
    END IF;
END;
$$;
DROP TABLE IF EXISTS ernasa_control.nexus_audit, ernasa_control.nexus_memory, ernasa_control.nexus_turns,
    ernasa_control.nexus_sessions, ernasa_control.nexus_calls, ernasa_control.nexus_suppressions,
    ernasa_control.nexus_leads, ernasa_control.nexus_costs, ernasa_control.nexus_reports,
    ernasa_control.nexus_approvals, ernasa_control.nexus_messages, ernasa_control.nexus_tasks,
    ernasa_control.nexus_agent_settings, ernasa_control.nexus_settings;
DROP FUNCTION IF EXISTS ernasa_control.nexus_append_only();
