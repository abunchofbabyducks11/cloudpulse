# GitHub Actions OIDC provider and deployment role.
# The deploy role can manage only the application resources listed in its policy.
resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]

  tags = {
    Name = "${local.name_prefix}-github-oidc"
  }
}

data "aws_iam_policy_document" "github_assume" {
  statement {
    sid     = "GitHubActionsOIDC"
    effect  = "Allow"
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = [local.github_oidc_subject]
    }
  }
}

resource "aws_iam_role" "github_deploy" {
  name                 = "${local.name_prefix}-gha-deploy"
  assume_role_policy   = data.aws_iam_policy_document.github_assume.json
  max_session_duration = 3600

  tags = {
    Name = "${local.name_prefix}-gha-deploy"
  }
}

data "aws_iam_policy_document" "github_deploy" {
  statement {
    sid    = "TerraformStateObjects"
    effect = "Allow"

    actions = [
      "s3:GetObject",
      "s3:PutObject",
      "s3:DeleteObject",
    ]

    resources = [
      local.state_object_arn,
      local.state_lock_arn,
    ]
  }

  statement {
    sid       = "TerraformStateBucketList"
    effect    = "Allow"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = [aws_s3_bucket.tfstate.arn]
  }

  statement {
    sid     = "EcrLogin"
    effect  = "Allow"
    actions = ["ecr:GetAuthorizationToken"]
    # AWS requires Resource "*" for GetAuthorizationToken (no resource-level support).
    resources = ["*"]
  }

  statement {
    sid    = "EcrPushPull"
    effect = "Allow"

    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:CompleteLayerUpload",
      "ecr:GetDownloadUrlForLayer",
      "ecr:InitiateLayerUpload",
      "ecr:PutImage",
      "ecr:UploadLayerPart",
    ]

    resources = [aws_ecr_repository.app.arn]
  }

  statement {
    sid    = "DynamoDbTableManagement"
    effect = "Allow"

    actions = [
      "dynamodb:CreateTable",
      "dynamodb:DeleteTable",
      "dynamodb:DescribeContinuousBackups",
      "dynamodb:DescribeTable",
      "dynamodb:DescribeTimeToLive",
      "dynamodb:ListTagsOfResource",
      "dynamodb:TagResource",
      "dynamodb:UntagResource",
      "dynamodb:UpdateTable",
      "dynamodb:UpdateTimeToLive",
    ]

    resources = [local.table_arn]
  }

  statement {
    sid    = "VpcNetworkingWrite"
    effect = "Allow"

    # Network resource actions support resource-level permissions; scope them
    # to these resource types in this account and region. Resource IDs are
    # generated during apply, so ARN-type wildcards are required.
    actions = [
      "ec2:AttachInternetGateway",
      "ec2:AssociateRouteTable",
      "ec2:AuthorizeSecurityGroupEgress",
      "ec2:AuthorizeSecurityGroupIngress",
      "ec2:CreateInternetGateway",
      "ec2:CreateRoute",
      "ec2:CreateRouteTable",
      "ec2:CreateSecurityGroup",
      "ec2:CreateSubnet",
      "ec2:CreateTags",
      "ec2:CreateVpc",
      "ec2:DeleteInternetGateway",
      "ec2:DeleteRoute",
      "ec2:DeleteRouteTable",
      "ec2:DeleteSecurityGroup",
      "ec2:DeleteSubnet",
      "ec2:DeleteTags",
      "ec2:DeleteVpc",
      "ec2:DetachInternetGateway",
      "ec2:DisassociateRouteTable",
      "ec2:ModifySubnetAttribute",
      "ec2:ModifyVpcAttribute",
      "ec2:RevokeSecurityGroupEgress",
      "ec2:RevokeSecurityGroupIngress",
      "ec2:UpdateSecurityGroupRuleDescriptionsEgress",
      "ec2:UpdateSecurityGroupRuleDescriptionsIngress",
    ]

    resources = [
      "arn:${local.partition}:ec2:${var.aws_region}:${local.account_id}:vpc/*",
      "arn:${local.partition}:ec2:${var.aws_region}:${local.account_id}:subnet/*",
      "arn:${local.partition}:ec2:${var.aws_region}:${local.account_id}:internet-gateway/*",
      "arn:${local.partition}:ec2:${var.aws_region}:${local.account_id}:route-table/*",
      "arn:${local.partition}:ec2:${var.aws_region}:${local.account_id}:security-group/*",
    ]
  }

  statement {
    sid    = "VpcNetworkingDescribe"
    effect = "Allow"

    # AWS EC2 Describe* actions do not support resource-level permissions.
    actions = [
      "ec2:DescribeAccountAttributes",
      "ec2:DescribeAvailabilityZones",
      "ec2:DescribeInternetGateways",
      "ec2:DescribeNetworkAcls",
      "ec2:DescribeNetworkInterfaces",
      "ec2:DescribeRouteTables",
      "ec2:DescribeSecurityGroupRules",
      "ec2:DescribeSecurityGroups",
      "ec2:DescribeSubnets",
      "ec2:DescribeTags",
      "ec2:DescribeVpcAttribute",
      "ec2:DescribeVpcs",
    ]

    resources = ["*"]
  }

  statement {
    sid    = "EcsClusterManagement"
    effect = "Allow"

    actions = [
      "ecs:CreateCluster",
      "ecs:DeleteCluster",
      "ecs:DescribeClusters",
    ]

    resources = [local.ecs_cluster_arn]
  }

  statement {
    sid    = "EcsServiceManagement"
    effect = "Allow"

    actions = [
      "ecs:CreateService",
      "ecs:DeleteService",
      "ecs:DescribeServices",
      "ecs:UpdateService",
    ]

    resources = [local.ecs_service_arn]
  }

  statement {
    sid     = "EcsTaskDefinitionRegistration"
    effect  = "Allow"
    actions = ["ecs:RegisterTaskDefinition"]

    resources = [local.ecs_task_definition_arn]
  }

  statement {
    sid     = "EcsTaskDescribe"
    effect  = "Allow"
    actions = ["ecs:DescribeTasks"]

    resources = ["${local.ecs_task_arn_prefix}*"]
  }

  statement {
    sid    = "EcsTagging"
    effect = "Allow"

    actions = [
      "ecs:ListTagsForResource",
      "ecs:TagResource",
      "ecs:UntagResource",
    ]

    resources = [
      local.ecs_cluster_arn,
      local.ecs_service_arn,
      local.ecs_task_definition_arn,
    ]
  }

  statement {
    sid    = "EcsAccountLevelTaskDefinitionActions"
    effect = "Allow"

    # AWS ECS List* actions are account-scoped and require Resource "*".
    # ecs:DescribeTaskDefinition and ecs:DeregisterTaskDefinition also require
    # "*": scoping them to the task-definition ARN makes Terraform's
    # post-create read fail with "couldn't find resource" and blocks
    # replacement/deregistration with AccessDenied.
    actions = [
      "ecs:DescribeTaskDefinition",
      "ecs:DeregisterTaskDefinition",
      "ecs:ListClusters",
      "ecs:ListServices",
      "ecs:ListTaskDefinitionFamilies",
      "ecs:ListTaskDefinitions",
      "ecs:ListTasks",
    ]

    resources = ["*"]
  }

  statement {
    sid     = "CloudWatchLogsDescribe"
    effect  = "Allow"
    actions = ["logs:DescribeLogGroups"]
    # logs:DescribeLogGroups does not support resource-level permissions.
    resources = ["*"]
  }

  statement {
    sid    = "CloudWatchLogsManagement"
    effect = "Allow"

    # AWS provider v6 uses the current resource tagging API; the legacy
    # ListTagsLogGroup/TagLogGroup/UntagLogGroup actions are deprecated.
    actions = [
      "logs:CreateLogGroup",
      "logs:DeleteLogGroup",
      "logs:ListTagsForResource",
      "logs:PutRetentionPolicy",
      "logs:TagResource",
      "logs:UntagResource",
    ]

    resources = [
      local.log_group_arn,
      "${local.log_group_arn}:*",
    ]
  }

  statement {
    sid     = "CloudWatchAlarmsDescribe"
    effect  = "Allow"
    actions = ["cloudwatch:DescribeAlarms"]
    # cloudwatch:DescribeAlarms does not support resource-level permissions.
    resources = ["*"]
  }

  statement {
    sid    = "CloudWatchAlarmsManagement"
    effect = "Allow"

    actions = [
      "cloudwatch:DeleteAlarms",
      "cloudwatch:ListTagsForResource",
      "cloudwatch:PutMetricAlarm",
      "cloudwatch:TagResource",
      "cloudwatch:UntagResource",
    ]

    resources = ["${local.alarm_arn_prefix}*"]
  }

  statement {
    sid    = "SnsTopicAndSubscriptions"
    effect = "Allow"

    actions = [
      "sns:CreateTopic",
      "sns:DeleteTopic",
      "sns:GetSubscriptionAttributes",
      "sns:GetTopicAttributes",
      "sns:ListSubscriptionsByTopic",
      "sns:ListTagsForResource",
      "sns:SetSubscriptionAttributes",
      "sns:SetTopicAttributes",
      "sns:Subscribe",
      "sns:TagResource",
      "sns:Unsubscribe",
      "sns:UntagResource",
    ]

    resources = ["${local.sns_topic_arn}*"]
  }

  statement {
    sid    = "PassEcsTaskRoles"
    effect = "Allow"

    actions   = ["iam:PassRole"]
    resources = [aws_iam_role.ecs_task_execution.arn, aws_iam_role.ecs_task.arn]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ecs-tasks.amazonaws.com"]
    }
  }

  statement {
    sid       = "ReadEcsTaskRoles"
    effect    = "Allow"
    actions   = ["iam:GetRole"]
    resources = [aws_iam_role.ecs_task_execution.arn, aws_iam_role.ecs_task.arn]
  }

  statement {
    sid     = "CallerIdentity"
    effect  = "Allow"
    actions = ["sts:GetCallerIdentity"]
    # STS GetCallerIdentity cannot be scoped to a resource; "*" is required.
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "github_deploy" {
  name   = "${local.name_prefix}-gha-deploy"
  role   = aws_iam_role.github_deploy.id
  policy = data.aws_iam_policy_document.github_deploy.json
}
