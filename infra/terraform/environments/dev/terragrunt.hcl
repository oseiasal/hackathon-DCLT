include "root" {
  path = find_in_parent_folders("root.hcl")
}

terraform {
  source = "../../modules//environment"
}

locals {
  alert_email  = get_env("FINOPS_ALERT_EMAIL", "")
  alert_emails = local.alert_email != "" ? [local.alert_email] : []
}

inputs = {
  eks_cluster_name        = "solidarytech-dev-eks"
  eks_cluster_version     = "1.36"
  eks_node_instance_types = ["t3.medium"]
  eks_capacity_type       = "ON_DEMAND"
  eks_node_desired_size   = 3
  eks_node_min_size       = 1
  eks_node_max_size       = 5
  eks_admin_principal_arns = [
    "arn:aws:iam::665303623973:role/solidarytech-github-actions-role",
    "arn:aws:iam::665303623973:user/terraform",
  ]
  vpc_cidr                    = "10.0.0.0/16"
  az_count                    = 2
  single_nat_gateway          = true
  sqs_queue_name              = "solidary-donations"
  dynamodb_table_name         = "SolidaryTechVolunteers"
  dynamodb_ngo_index_name     = "ngo_id-index"
  dynamodb_enable_pitr        = true
  rds_instance_class          = "db.t3.micro"
  rds_multi_az                = false
  rds_backup_retention_period = 7
  rds_skip_final_snapshot     = true
  rds_deletion_protection     = false
  elasticache_node_type       = "cache.t3.micro"
  monthly_budget_limit_usd    = 50
  alert_emails                = local.alert_emails
}
