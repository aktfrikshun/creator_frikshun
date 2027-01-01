-- Code-only candidate: explicit reviewed migration on a SYNTHETIC fixture first.
-- Never run at web startup. No production passwords, no existing schema changes.
-- Operator must create independent roles beforehand and verify exact database.
BEGIN;
DO $guard$
BEGIN
  IF current_setting('creator.private_editor_migration_scope',true) IS DISTINCT FROM 'reviewed-private-editor-v1' THEN RAISE EXCEPTION 'explicit reviewed migration scope required'; END IF;
  IF current_database() <> 'creator_private_rehearsal' THEN RAISE EXCEPTION 'unexpected database'; END IF;
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname='creator_private_editor') THEN RAISE EXCEPTION 'editor schema already exists'; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='creator_cockpit_phase2_owner' AND NOT rolcanlogin AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication AND NOT rolbypassrls AND NOT EXISTS(SELECT 1 FROM pg_auth_members WHERE member=pg_roles.oid)) THEN RAISE EXCEPTION 'invalid function owner'; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='creator_cockpit_phase2_editor' AND rolcanlogin AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication AND NOT rolbypassrls AND NOT EXISTS(SELECT 1 FROM pg_auth_members WHERE member=pg_roles.oid)) THEN RAISE EXCEPTION 'invalid editor role'; END IF;
END $guard$;
CREATE SCHEMA creator_private_editor;
REVOKE ALL ON SCHEMA creator_private_editor FROM PUBLIC;
GRANT USAGE ON SCHEMA creator_private_editor TO creator_cockpit_phase2_owner,creator_cockpit_phase2_editor;
GRANT USAGE ON SCHEMA public TO creator_cockpit_phase2_owner;
GRANT SELECT (id,artifact_id,status,archived,updated_at) ON public.creator_post_drafts TO creator_cockpit_phase2_owner;
GRANT UPDATE (caption,hashtags,call_to_action,updated_at) ON public.creator_post_drafts TO creator_cockpit_phase2_owner;
GRANT SELECT (id,visibility,archived) ON public.creator_artifacts TO creator_cockpit_phase2_owner;
GRANT SELECT (post_draft_id) ON public.creator_post_publications TO creator_cockpit_phase2_owner;
CREATE FUNCTION creator_private_editor.save_private_draft(p_artifact integer,p_draft integer,p_revision timestamptz,p_caption text,p_tags jsonb,p_cta text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $fn$
DECLARE changed integer;
BEGIN
  IF p_artifact IS NULL OR p_draft IS NULL OR p_artifact<1 OR p_draft<1 OR p_revision IS NULL OR p_caption IS NULL OR length(p_caption)>6000 OR p_cta IS NULL OR length(p_cta)>200 OR p_tags IS NULL OR jsonb_typeof(p_tags)<>'array' OR jsonb_array_length(p_tags)>30 THEN RETURN 'invalid'; END IF;
  IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_tags) v WHERE jsonb_typeof(v)<>'string' OR length(v#>>'{}')>100 OR length(v#>>'{}')<1) THEN RETURN 'invalid'; END IF;
  UPDATE public.creator_post_drafts d SET caption=p_caption,hashtags=p_tags::json,call_to_action=p_cta,updated_at=clock_timestamp()
  WHERE d.id=p_draft AND d.artifact_id=p_artifact AND d.archived IS FALSE AND d.status='draft' AND d.updated_at=p_revision
    AND EXISTS (SELECT 1 FROM public.creator_artifacts a WHERE a.id=p_artifact AND a.visibility='private' AND a.archived IS FALSE)
    AND NOT EXISTS (SELECT 1 FROM public.creator_post_publications p WHERE p.post_draft_id=d.id);
  GET DIAGNOSTICS changed=ROW_COUNT;
  IF changed=1 THEN RETURN 'saved'; END IF;
  RETURN 'conflict';
END $fn$;
ALTER FUNCTION creator_private_editor.save_private_draft(integer,integer,timestamptz,text,jsonb,text) OWNER TO creator_cockpit_phase2_owner;
REVOKE ALL ON FUNCTION creator_private_editor.save_private_draft(integer,integer,timestamptz,text,jsonb,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION creator_private_editor.save_private_draft(integer,integer,timestamptz,text,jsonb,text) TO creator_cockpit_phase2_editor;
COMMIT;
