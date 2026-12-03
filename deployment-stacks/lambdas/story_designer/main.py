"""Lambda handler that designs and stores the daily story.

Flow: generate a fresh scenario -> let the StoryDesigner AgentCore runtime
design the story -> store it in S3 and DynamoDB.
"""

from config.logger import configure_logger
from models.story import StoryRecord
from service.agent_runtime import StoryDesignerRuntime
from service.scenario_generator import ScenarioGenerator
from service.story_repository import StoryRepository

logger = configure_logger(__name__)

# Created once per container so warm invocations reuse the AWS clients.
scenario_generator = ScenarioGenerator()
story_designer_runtime = StoryDesignerRuntime()
story_repository = StoryRepository()


def handler(event: dict, context: object) -> dict:
    """Generate a scenario, invoke the StoryDesigner runtime, and store the story."""
    scenario = scenario_generator.generate(story_repository.recent_scenarios())
    logger.info("Generated scenario: %s", scenario)

    story = story_designer_runtime.design_story(scenario)
    record = StoryRecord.new()
    story_repository.save(story, record)
    logger.info("Stored story %s at %s", record.story_id, record.story_object_path)

    return story.model_dump(mode="json")
