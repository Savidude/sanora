"""One-off: stop DynamoDB from deleting Tutor sessions that are already complete.

Sessions finished before `SessionRegistry.touch_session` started removing
`expires_at` still carry the old 7-day expiry. This removes it from every
`complete` session so the story calendar keeps showing them as completed.

Sessions DynamoDB has already deleted cannot be recovered.

    python keep_completed_sessions.py            # dry run: only lists
    python keep_completed_sessions.py --apply    # removes expires_at
"""

import argparse

import boto3
from boto3.dynamodb.conditions import Attr

REGION = "eu-central-1"
TABLE_NAME = "tutor-sessions-table"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE_NAME)
    scan = {
        "FilterExpression": Attr("status").eq("complete")
        & Attr("expires_at").exists(),
        "ProjectionExpression": "PK, SK, story_id, expires_at",
    }

    found = 0
    while True:
        page = table.scan(**scan)
        for item in page["Items"]:
            found += 1
            print(f"{item['PK']} {item['SK']} story={item.get('story_id')} "
                  f"expires_at={item['expires_at']}")
            if args.apply:
                table.update_item(
                    Key={"PK": item["PK"], "SK": item["SK"]},
                    UpdateExpression="REMOVE expires_at",
                    ConditionExpression="#s = :complete",
                    ExpressionAttributeNames={"#s": "status"},
                    ExpressionAttributeValues={":complete": "complete"},
                )
        if "LastEvaluatedKey" not in page:
            break
        scan["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    verb = "Updated" if args.apply else "Would update"
    print(f"{verb} {found} completed session(s).")


if __name__ == "__main__":
    main()
