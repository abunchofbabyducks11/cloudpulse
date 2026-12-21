resource "aws_ecs_cluster" "main" {
  name = "${local.name_prefix}-cluster"

  setting {
    name  = "containerInsights"
    value = "disabled"
  }

  tags = {
    Name = "${local.name_prefix}-cluster"
  }
}

resource "aws_ecs_task_definition" "app" {
  family                   = "${local.name_prefix}-app"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = var.task_execution_role_arn
  task_role_arn            = var.task_role_arn

  container_definitions = jsonencode([
    {
      name      = "app"
      image     = var.container_image
      essential = true

      portMappings = [
        {
          containerPort = 8000
          hostPort      = 8000
          protocol      = "tcp"
        },
      ]

      environment = [
        {
          name  = "CLOUDPULSE_STORAGE"
          value = "dynamodb"
        },
        {
          name  = "CLOUDPULSE_TABLE_NAME"
          value = var.table_name
        },
        {
          name  = "CLOUDPULSE_AWS_REGION"
          value = var.aws_region
        },
        {
          name  = "CLOUDPULSE_CONFIG_PATH"
          value = "/app/config/services.yaml"
        },
        {
          name  = "CLOUDPULSE_LOG_LEVEL"
          value = var.app_log_level
        },
        {
          name  = "CLOUDPULSE_RETENTION_DAYS"
          value = tostring(var.app_retention_days)
        },
        {
          name  = "CLOUDPULSE_MAX_CONCURRENCY"
          value = tostring(var.max_concurrency)
        },
        {
          name  = "CLOUDPULSE_SHUTDOWN_TIMEOUT"
          value = tostring(var.shutdown_timeout)
        },
        {
          name  = "CLOUDPULSE_APP_VERSION"
          value = var.app_version
        },
        # CLOUDPULSE_DYNAMODB_ENDPOINT_URL is intentionally not set in AWS.
      ]

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.app.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "ecs"
        }
      }

      # Exec-form CMD avoids relying on a shell or curl in the image.
      healthCheck = {
        command = [
          "CMD",
          "python",
          "-c",
          "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2).status == 200 else 1)",
        ]
        interval    = 30
        timeout     = 5
        retries     = 3
        startPeriod = 30
      }
    },
  ])

  tags = {
    Name = "${local.name_prefix}-app"
  }
}

resource "aws_ecs_service" "app" {
  name            = "${local.name_prefix}-app"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.app.arn
  desired_count   = 1
  launch_type     = "FARGATE"

  deployment_minimum_healthy_percent = 100
  deployment_maximum_percent         = 200

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.task.id]
    assign_public_ip = true
  }

  depends_on = [aws_dynamodb_table.checks]

  tags = {
    Name = "${local.name_prefix}-app"
  }
}
