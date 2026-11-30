"""HR outreach: companies, outreach campaigns, campaign schedules, Gmail auth state.

Additive only: new tables plus nullable / server-defaulted columns, so existing rows are kept as-is.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-01 00:05:27.703260
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('scheduler_leases',
    sa.Column('name', sa.String(length=60), nullable=False),
    sa.Column('owner', sa.String(length=120), nullable=False),
    sa.Column('expires_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('name')
    )
    op.create_table('companies',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('norm_name', sa.String(length=200), nullable=False),
    sa.Column('domain', sa.String(length=253), nullable=True),
    sa.Column('website_url', sa.String(length=500), nullable=False),
    sa.Column('careers_url', sa.String(length=1500), nullable=False),
    sa.Column('ats_type', sa.String(length=40), nullable=False),
    sa.Column('ats_identifier', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('industry', sa.String(length=200), nullable=False),
    sa.Column('products', sa.Text(), nullable=False),
    sa.Column('tech_focus', sa.JSON(), nullable=False),
    sa.Column('company_size', sa.String(length=100), nullable=False),
    sa.Column('research_status', sa.String(length=20), nullable=False),
    sa.Column('research_error', sa.Text(), nullable=False),
    sa.Column('research_sources', sa.JSON(), nullable=False),
    sa.Column('research_log', sa.JSON(), nullable=False),
    sa.Column('researched_at', sa.DateTime(), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('additional_info', sa.Text(), nullable=False),
    sa.Column('notes', sa.Text(), nullable=False),
    sa.Column('source_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['source_id'], ['job_sources.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('domain')
    )
    with op.batch_alter_table('companies', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_companies_norm_name'), ['norm_name'], unique=False)
        batch_op.create_index(batch_op.f('ix_companies_status'), ['status'], unique=False)

    op.create_table('outreach_campaigns',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('company_id', sa.Integer(), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('schedule_kind', sa.String(length=20), nullable=False),
    sa.Column('interval_days', sa.Integer(), nullable=False),
    sa.Column('start_at', sa.DateTime(), nullable=True),
    sa.Column('max_attempts', sa.Integer(), nullable=False),
    sa.Column('max_per_day', sa.Integer(), nullable=False),
    sa.Column('automation_enabled', sa.Boolean(), nullable=False),
    sa.Column('pause_recipient_on_reply', sa.Boolean(), nullable=False),
    sa.Column('custom_note', sa.Text(), nullable=False),
    sa.Column('approved_at', sa.DateTime(), nullable=True),
    sa.Column('approved_by', sa.String(length=80), nullable=False),
    sa.Column('approval_hash', sa.String(length=64), nullable=False),
    sa.Column('activated_at', sa.DateTime(), nullable=True),
    sa.Column('paused_reason', sa.String(length=300), nullable=False),
    sa.Column('stop_reason', sa.String(length=300), nullable=False),
    sa.Column('last_run_at', sa.DateTime(), nullable=True),
    sa.Column('last_run_note', sa.String(length=500), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint('interval_days BETWEEN 1 AND 7', name='ck_campaign_interval'),
    sa.CheckConstraint('max_attempts BETWEEN 1 AND 10', name='ck_campaign_attempts'),
    sa.CheckConstraint('max_per_day BETWEEN 1 AND 50', name='ck_campaign_per_day'),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('outreach_campaigns', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_outreach_campaigns_company_id'), ['company_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_outreach_campaigns_status'), ['status'], unique=False)

    op.create_table('campaign_positions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('campaign_id', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('sort_order', sa.Integer(), nullable=False),
    sa.Column('job_id', sa.Integer(), nullable=True),
    sa.Column('resume_id', sa.Integer(), nullable=True),
    sa.Column('resume_choice_required', sa.Boolean(), nullable=False),
    sa.Column('resume_recommendation', sa.JSON(), nullable=False),
    sa.Column('match', sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(['campaign_id'], ['outreach_campaigns.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['job_id'], ['job_postings.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['resume_id'], ['resumes.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('campaign_id', 'title', name='uq_campaign_position_title')
    )
    with op.batch_alter_table('campaign_positions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_campaign_positions_campaign_id'), ['campaign_id'], unique=False)

    op.create_table('campaign_targets',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('campaign_id', sa.Integer(), nullable=False),
    sa.Column('position_id', sa.Integer(), nullable=False),
    sa.Column('contact_id', sa.Integer(), nullable=False),
    sa.Column('application_id', sa.Integer(), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('next_send_at', sa.DateTime(), nullable=True),
    sa.Column('last_sent_at', sa.DateTime(), nullable=True),
    sa.Column('emails_sent', sa.Integer(), nullable=False),
    sa.Column('stop_reason', sa.String(length=300), nullable=False),
    sa.Column('retry_after', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['application_id'], ['applications.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['campaign_id'], ['outreach_campaigns.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['contact_id'], ['contacts.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['position_id'], ['campaign_positions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('position_id', 'contact_id', name='uq_target_position_contact')
    )
    with op.batch_alter_table('campaign_targets', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_campaign_targets_application_id'), ['application_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_campaign_targets_campaign_id'), ['campaign_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_campaign_targets_contact_id'), ['contact_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_campaign_targets_next_send_at'), ['next_send_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_campaign_targets_position_id'), ['position_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_campaign_targets_status'), ['status'], unique=False)

    with op.batch_alter_table('applications', schema=None) as batch_op:
        batch_op.add_column(sa.Column('company_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_applications_company_id'), ['company_id'], unique=False)
        batch_op.create_foreign_key('fk_applications_company_id', 'companies', ['company_id'], ['id'], ondelete='SET NULL')

    with op.batch_alter_table('contacts', schema=None) as batch_op:
        batch_op.add_column(sa.Column('company_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_contacts_company_id'), ['company_id'], unique=False)
        batch_op.create_foreign_key('fk_contacts_company_id', 'companies', ['company_id'], ['id'], ondelete='SET NULL')

    with op.batch_alter_table('email_drafts', schema=None) as batch_op:
        batch_op.add_column(sa.Column('campaign_target_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('sequence', sa.Integer(), nullable=False, server_default='1'))
        batch_op.add_column(sa.Column('approved_content_hash', sa.String(length=64), nullable=False, server_default=''))
        batch_op.create_index(batch_op.f('ix_email_drafts_campaign_target_id'), ['campaign_target_id'], unique=False)
        batch_op.create_foreign_key('fk_email_drafts_campaign_target_id', 'campaign_targets', ['campaign_target_id'], ['id'], ondelete='SET NULL')

    with op.batch_alter_table('gmail_sync_state', schema=None) as batch_op:
        batch_op.add_column(sa.Column('auth_error', sa.Text(), nullable=False, server_default=''))
        batch_op.add_column(sa.Column('auth_error_at', sa.DateTime(), nullable=True))

    with op.batch_alter_table('job_postings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('company_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('department', sa.String(length=200), nullable=False, server_default=''))
        batch_op.create_index(batch_op.f('ix_job_postings_company_id'), ['company_id'], unique=False)
        batch_op.create_foreign_key('fk_job_postings_company_id', 'companies', ['company_id'], ['id'], ondelete='SET NULL')

    with op.batch_alter_table('user_profile', schema=None) as batch_op:
        batch_op.add_column(sa.Column('automation_opt_in', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column('automation_emergency_stop', sa.Boolean(), nullable=False, server_default=sa.false()))



def downgrade() -> None:
    with op.batch_alter_table('user_profile', schema=None) as batch_op:
        batch_op.drop_column('automation_emergency_stop')
        batch_op.drop_column('automation_opt_in')

    with op.batch_alter_table('job_postings', schema=None) as batch_op:
        batch_op.drop_constraint('fk_job_postings_company_id', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_job_postings_company_id'))
        batch_op.drop_column('department')
        batch_op.drop_column('company_id')

    with op.batch_alter_table('gmail_sync_state', schema=None) as batch_op:
        batch_op.drop_column('auth_error_at')
        batch_op.drop_column('auth_error')

    with op.batch_alter_table('email_drafts', schema=None) as batch_op:
        batch_op.drop_constraint('fk_email_drafts_campaign_target_id', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_email_drafts_campaign_target_id'))
        batch_op.drop_column('approved_content_hash')
        batch_op.drop_column('sequence')
        batch_op.drop_column('campaign_target_id')

    with op.batch_alter_table('contacts', schema=None) as batch_op:
        batch_op.drop_constraint('fk_contacts_company_id', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_contacts_company_id'))
        batch_op.drop_column('company_id')

    with op.batch_alter_table('applications', schema=None) as batch_op:
        batch_op.drop_constraint('fk_applications_company_id', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_applications_company_id'))
        batch_op.drop_column('company_id')

    with op.batch_alter_table('campaign_targets', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_campaign_targets_status'))
        batch_op.drop_index(batch_op.f('ix_campaign_targets_position_id'))
        batch_op.drop_index(batch_op.f('ix_campaign_targets_next_send_at'))
        batch_op.drop_index(batch_op.f('ix_campaign_targets_contact_id'))
        batch_op.drop_index(batch_op.f('ix_campaign_targets_campaign_id'))
        batch_op.drop_index(batch_op.f('ix_campaign_targets_application_id'))

    op.drop_table('campaign_targets')
    with op.batch_alter_table('campaign_positions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_campaign_positions_campaign_id'))

    op.drop_table('campaign_positions')
    with op.batch_alter_table('outreach_campaigns', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_outreach_campaigns_status'))
        batch_op.drop_index(batch_op.f('ix_outreach_campaigns_company_id'))

    op.drop_table('outreach_campaigns')
    with op.batch_alter_table('companies', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_companies_status'))
        batch_op.drop_index(batch_op.f('ix_companies_norm_name'))

    op.drop_table('companies')
    op.drop_table('scheduler_leases')
