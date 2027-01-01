import { check, Match } from "meteor/check";
import { z } from "zod";
import { allowedEmptyString, foreignKey } from "../typedModel/customTypes";
import type { ModelType } from "../typedModel/Model";
import { Url } from "../typedModel/regexes";
import SoftDeletedModel from "../typedModel/SoftDeletedModel";
import withCommon from "../typedModel/withCommon";

const UserMentionBlock = z.object({
  type: z.literal("mention"),
  userId: foreignKey,
});
export type ChatMessageMentionNodeType = z.infer<typeof UserMentionBlock>;

// Groups of people that a message can mention. "operator" is everyone with that
// role in the hunt. The others depend on the puzzle the message is in (see
// imports/server/puzzleAudience.ts):
// - "here" is everyone who has the puzzle open or is working on it
// - "puzzle" adds everyone who ever worked on it or bookmarked it
export const MentionableRoles = ["operator", "here", "puzzle"] as const;
export type MentionableRole = (typeof MentionableRoles)[number];

const RoleMentionBlock = z.object({
  type: z.literal("role-mention"),
  roleId: z.enum(MentionableRoles),
});
export type ChatMessageRoleMentionNodeType = z.infer<typeof RoleMentionBlock>;

const ImageBlock = z.object({
  type: z.literal("image"),
  url: z.string().regex(Url),
});
export type ChatMessageImageNodeType = z.infer<typeof ImageBlock>;

const TextBlock = z.object({
  text: allowedEmptyString,
});
export type ChatMessageTextNodeType = z.infer<typeof TextBlock>;

const ContentNode = z.union([
  UserMentionBlock,
  RoleMentionBlock,
  ImageBlock,
  TextBlock,
]);
export type ChatMessageContentNodeType = z.infer<typeof ContentNode>;

export const ChatMessageContent = z.object({
  type: z.literal("message"),
  children: ContentNode.array(),
});
export type ChatMessageContentType = z.infer<typeof ChatMessageContent>;

export const ChatMessagePattern: Match.Pattern = {
  type: "message",
  children: [
    Match.OneOf(
      {
        type: "mention",
        userId: String,
      },
      {
        type: "role-mention",
        roleId: Match.OneOf(...MentionableRoles),
      },
      {
        type: "image",
        url: String,
      },
      {
        text: String,
      },
    ),
  ],
};

export function checkChatMessageContent(
  content: unknown,
): asserts content is ChatMessageContentType {
  check(content, ChatMessagePattern);
}

export function contentFromMessage(msg: string): ChatMessageContentType {
  return {
    type: "message" as const,
    children: [{ text: msg }],
  };
}

const ChatMessage = withCommon(
  z.object({
    hunt: foreignKey,
    // The puzzle to which this chat was sent.
    puzzle: foreignKey,
    // The message contents. Optional if the message has been deleted.
    content: ChatMessageContent.optional(),
    // If absent, this message is considered a "system" message
    sender: foreignKey.optional(),
    // The date this message was sent.  Used for ordering chats in the log.
    timestamp: z.date(),
    // If true, the message has been edited.
    edited: z.literal(true).optional(),
  }),
);
const ChatMessages = new SoftDeletedModel("jr_chatmessages", ChatMessage);
ChatMessages.addIndex({ deleted: 1, puzzle: 1 });
ChatMessages.addIndex({ hunt: 1, createdAt: 1 });
ChatMessages.addIndex({ hunt: 1, timestamp: 1 });
export type ChatMessageType = ModelType<typeof ChatMessages>;

export default ChatMessages;
